// SPDX-License-Identifier: Apache-2.0
#include <aigpu/ccl/tensor.hpp>
#include "program.hpp"

#include <cstring>
#include <optional>

namespace aigpu::ccl {

struct Participant::State {
  State(const Plan& plan, Rank rank, std::optional<TensorPlan> tensors = std::nullopt)
      : plan(plan)
      , tensors(std::move(tensors))
      , local(this->plan.local(rank))
      , extent(this->plan.layout().at(rank))
      , request(this->plan.layout().request())
      , width(element_bytes(request.type))
      , arithmetic(reduces(request.operation))
      , arena(local.stats.workspace_bytes - extent.output_bytes) {}

  // A segment boundary may cut through a tensor row. Each invocation
  // receives a physical tensor byte offset and a wire interval.
  template <typename Visitor>
  void visit(const Block& part, bool input, Visitor visitor) const {
    std::size_t offset = input ? part.input_offset : part.output_offset;
    if (!tensors) {
      visitor(offset, 0, part.elements);
      return;
    }
    const auto& side = input ? tensors->input(local.rank) : tensors->output(local.rank);
    for (std::size_t i = 0; i < part.elements;) {
      const auto region = side.locate(offset);
      detail::invariant(region.bytes % width == 0, "tensor run contains a partial element");
      const auto count = std::min(part.elements - i, region.bytes / width);
      visitor(region.offset, i * detail::wire_width(request), count);
      offset += count * width;
      i += count;
    }
  }

  void snapshot(const std::uint8_t* source) {
    for (const auto& slot : local.slots) {
      const auto& part = plan.segments()[slot.segment].extent;
      if (detail::includes(part.source, local.rank)) {
        visit(part, true, [&](std::size_t offset, std::size_t wire, std::size_t count) {
          auto* packet = arena.data() + slot.offset + wire;
          if (arithmetic) {
            detail::lift(request, source + offset, count, packet);
          } else {
            std::memcpy(packet, source + offset, width * count);
          }
        });
      }
    }
  }

  void active() const {
    detail::require(!aborted, Code::aborted, "collective rank aborted after an invalid packet");
    detail::require(!finished, Code::invalid_order, "collective result already consumed");
  }

  std::size_t event() const {
    active();
    detail::require(cursor < local.events.size(), Code::invalid_order, "no pending transfer");
    return local.events[cursor];
  }

  const Transfer& check(std::size_t index, bool send) const {
    detail::require(event() == index, Code::invalid_order, "unexpected collective transfer index");
    const auto& transfer = plan.transfers()[index];
    detail::require(local.rank == (send ? transfer.source : transfer.destination),
                    Code::invalid_order, "unexpected collective transfer direction");
    return transfer;
  }

  void accept(const Transfer& transfer, const std::uint8_t* payload) {
    const auto& segment = plan.segments()[transfer.segment];
    const auto count = segment.extent.elements;
    auto* destination = arena.data() + local.slot(transfer.segment).offset;
    if (arithmetic) {
      detail::validate_packet(request.reduction, payload, count);
    }
    if (transfer.action == Action::combine) {
      detail::combine(request.reduction, payload, count, destination);
    } else {
      std::memcpy(destination, payload, segment.wire_bytes);
    }
  }

  Result result() const {
    Result result;
    result.bytes.resize(extent.output_bytes);
    for (const auto& slot : local.slots) {
      const auto& part = plan.segments()[slot.segment].extent;
      if (detail::includes(part.destination, local.rank)) {
        visit(part, false, [&](std::size_t offset, std::size_t wire, std::size_t count) {
          const auto* packet = arena.data() + slot.offset + wire;
          auto* destination = result.bytes.data() + offset;
          if (arithmetic) {
            result.saturated += detail::publish(request, plan.layout().ranks(), packet,
                                                count, destination);
          } else {
            std::memcpy(destination, packet, width * count);
          }
        });
      }
    }
    return result;
  }

  const Plan plan;
  const std::optional<TensorPlan> tensors;
  const LocalPlan& local;
  const Extent& extent;
  const Request& request;
  const std::size_t width;
  const bool arithmetic;
  Bytes arena;
  std::size_t cursor = 0;
  bool finished = false;
  bool aborted = false;
};

Participant::Participant(std::unique_ptr<State> state)
    : state_(std::move(state)) {}

Participant::Participant(Participant&&) noexcept = default;
Participant& Participant::operator=(Participant&&) noexcept = default;
Participant::~Participant() = default;

Participant Participant::begin(const Plan& plan, Rank rank, Input input) {
  const auto& extent = plan.layout().at(rank);
  detail::require(input.bytes == extent.input_bytes, Code::invalid_shape, "incorrect rank input size");
  detail::end_address(input.data, input.bytes);
  auto state = std::make_unique<State>(plan, rank);
  state->snapshot(static_cast<const std::uint8_t*>(input.data));
  return Participant(std::move(state));
}

Participant Participant::begin(const TensorPlan& plan, Rank rank, Input input) {
  detail::require(input.bytes == plan.input(rank).bytes(), Code::invalid_shape,
                  "incorrect tensor input size");
  detail::end_address(input.data, input.bytes);
  auto state = std::make_unique<State>(plan.plan(), rank, plan);
  state->snapshot(static_cast<const std::uint8_t*>(input.data));
  return Participant(std::move(state));
}

Participant::State& Participant::checked() const {
  detail::require(state_ != nullptr, Code::invalid_argument, "empty participant");
  return *state_;
}

Rank Participant::rank() const {
  return checked().local.rank;
}

bool Participant::ready() const {
  const auto& state = checked();
  return !state.finished && !state.aborted && state.cursor == state.local.events.size();
}

std::size_t Participant::remaining() const {
  const auto& state = checked();
  return state.local.events.size() - state.cursor;
}

std::size_t Participant::next() const {
  return checked().event();
}

Input Participant::send(std::size_t event) {
  auto& state = checked();
  const auto& transfer = state.check(event, true);
  const auto& slot = state.local.slot(transfer.segment);
  const auto bytes = state.plan.segments()[transfer.segment].wire_bytes;
  ++state.cursor;
  return {state.arena.data() + slot.offset, bytes};
}

void Participant::receive(std::size_t event, Input payload) {
  auto& state = checked();
  const auto& transfer = state.check(event, false);
  const auto bytes = state.plan.segments()[transfer.segment].wire_bytes;
  detail::require(payload.bytes == bytes, Code::invalid_shape, "incorrect transfer payload size");
  const auto end = detail::end_address(payload.data, payload.bytes);
  const auto arena = reinterpret_cast<std::uintptr_t>(state.arena.data());
  const auto source = reinterpret_cast<std::uintptr_t>(payload.data);
  detail::require(end <= arena || source >= arena + state.arena.size(),
                  Code::invalid_argument, "inbound packet aliases this rank's workspace");
  try {
    state.accept(transfer, static_cast<const std::uint8_t*>(payload.data));
  } catch (...) {
    // An invalid accumulator can be discovered partway through combining
    // the packet. Refuse all subsequent publication from this participant.
    state.aborted = true;
    throw;
  }
  ++state.cursor;
}

Result Participant::finish() {
  auto& state = checked();
  state.active();
  detail::require(remaining() == 0, Code::invalid_order, "collective rank still has pending events");
  auto result = state.result();
  state.finished = true;
  return result;
}

} // namespace aigpu::ccl
