// SPDX-License-Identifier: Apache-2.0
#include "execution.hpp"

#include <cstring>

namespace aigpu::ccl::mlp {
namespace detail {
namespace {

/// Queue staging limits concern the host side of a DMA operation. A
/// chunk may end inside a scalar, so advance using byte addresses only.
template <typename Function>
void chunks(const native::Queue& queue, const native::Buffer& buffer, Function transfer) {
  const auto limit = queue.options().staging_bytes;
  invariant(limit, "zero queue staging budget");
  for (std::size_t offset = 0; offset < buffer.size();) {
    const auto bytes = std::min(buffer.size() - offset, limit);
    transfer(buffer.slice(offset, bytes), offset);
    offset += bytes;
  }
}

native::Buffer& target(ResidentResult& output, std::size_t index) {
  invariant(index <= result, "bad resident MLP output index");
  return index == result ? output.output : output.gradients[index];
}

Floats read(const native::Queue& queue, const native::Buffer& buffer) {
  require(buffer.size() % sizeof(float) == 0, Code::invalid_shape,
          "resident FFN output does not contain whole FP32 elements");
  Floats values(buffer.size() / sizeof(float));
  if (buffer.size()) {
    download(queue, buffer, values.data());
  }
  return values;
}

} // namespace

void download(const native::Queue& queue, const native::Buffer& buffer, void* output) {
  auto* bytes = static_cast<std::uint8_t*>(output);
  chunks(queue, buffer, [&](const native::Buffer& chunk, std::size_t offset) {
    const auto copy = queue.read(chunk).get();
    invariant(copy.size() == chunk.size(), "incomplete MLP download");
    std::memcpy(bytes + offset, copy.data(), copy.size());
  });
}

void upload(const native::Queue& queue, const Partition& partition, const Resources& scratch,
            const Inputs& local, Dispatch& dispatch) {
  const auto& plan = partition.plan;
  queue.fill(scratch.frame.slice(plan.workspace(), plan.staging()), 0xff).wait();
  for (std::size_t i = 0; i < source_count; ++i) {
    auto part = plan.section(source_slot(i));
    if (part.bytes) {
      const auto input = source(local, i);
      invariant(input.bytes == part.bytes, "invalid resident FFN upload size");
      const auto* bytes = static_cast<const std::uint8_t*>(input.data);
      const auto destination = scratch.frame.slice(part.offset, part.bytes);
      chunks(queue, destination, [&](const native::Buffer& chunk, std::size_t offset) {
        queue.write(chunk, bytes + offset, chunk.size()).wait();
      });
      dispatch.upload_bytes = add(dispatch.upload_bytes, part.bytes);
    }
  }
  invariant(dispatch.upload_bytes == partition.share.input_bytes, "incomplete FFN upload");
}

void stage(const native::Queue& queue, const Schedule& schedule, const Partition& partition,
           const Resources& scratch, const native::Buffer& separate, ResidentResult& output) {
  const auto& plan = partition.plan;
  auto copy = [&](std::size_t index, const native::Buffer& buffer, std::size_t offset) {
    const auto part = plan.section(destination_slot(index));
    auto slice = buffer.slice(offset, part.bytes);
    queue.copy(slice, scratch.frame.slice(part.offset, part.bytes)).wait();
    output.dispatch.copied_bytes = add(output.dispatch.copied_bytes, part.bytes);
    return slice;
  };

  // Pack partials in collective order and reserve independent output
  // storage for private gradients before entering the group decision.
  for (const auto& segment : schedule.reduction.segments) {
    copy(segment.destination, scratch.outgoing, segment.first * sizeof(float));
  }
  std::size_t cursor = 0;
  for (std::size_t i = 0; i < destination_count; ++i) {
    const auto& field = partition.destinations[i];
    if (field.placement != Placement::replicated && field.bytes()) {
      target(output, i) = copy(i, separate, cursor);
      cursor = add(cursor, field.bytes());
    }
  }
  invariant(cursor == separate.size() && output.dispatch.copied_bytes == plan.staging(),
            "FFN result coverage differs from the output layout");
}

void expose(const Schedule& schedule, const resident::Result& reduced, ResidentResult& output) {
  invariant(reduced.output.size() == schedule.reduction.bytes && !reduced.receipt.saturated,
            "invalid resident MLP collective result");
  for (const auto& segment : schedule.reduction.segments) {
    const auto offset = segment.first * sizeof(float);
    const auto bytes = segment.elements * sizeof(float);
    target(output, segment.destination) = reduced.output.slice(offset, bytes);
  }
}

} // namespace detail

Outputs ResidentResult::read(native::Queue queue) const {
  detail::require(output.size() > 0, Code::invalid_argument, "empty resident MLP result");
  Outputs tensors;
  tensors.result = detail::read(queue, output);
  for (std::size_t i = 0; i < gradients.size(); ++i) {
    tensors.gradients[i] = detail::read(queue, gradients[i]);
  }
  return tensors;
}

} // namespace aigpu::ccl::mlp
