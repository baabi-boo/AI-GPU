// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

using namespace aigpu::ccl;
using namespace aigpu::ccl::capi;

aigpuCclStatus aigpuCclExecute(aigpuCclPlan plan, const aigpuCclBinding* bindings,
                              size_t count, aigpuCclStatistics* stats) {
  return protect([&] {
    auto operation = lookup<TensorPlan>(plan);
    require(count == operation.layout().ranks(), Code::invalid_shape,
            "incorrect number of collective bindings");
    array(bindings, count);
    if (stats) {
      array(stats, 1);
    }
    std::vector<Binding> host;
    host.reserve(count);
    for (size_t i = 0; i < count; ++i) {
      const auto& item = bindings[i];
      disjoint(stats, item.input, item.input_bytes);
      disjoint(stats, item.output, item.output_bytes);
      host.push_back({{item.input, item.input_bytes}, {item.output, item.output_bytes}});
    }
    const auto totals = execute(operation, host);
    if (stats) {
      *stats = {totals.transfers, totals.combined_elements, totals.saturated_elements,
                totals.payload_bytes};
    }
  });
}

aigpuCclStatus aigpuCclEncode(aigpuCclType type, aigpuCclOverflow overflow,
                             const float* values, size_t count, void* output, size_t bytes) {
  return protect([&] {
    auto kind = checked(type, Type::i8);
    auto policy = checked(overflow, Overflow::reject);
    require(bytes == detail::multiply(element_bytes(kind), count), Code::invalid_shape,
            "encoded byte count differs from scalar count");
    detail::end_address(output, bytes);
    array(values, count);
    if (count) {
      const auto data = encode(kind, {values, values + count}, policy);
      std::memcpy(output, data.data(), bytes);
    }
  });
}

aigpuCclStatus aigpuCclDecode(aigpuCclType type, const void* input, size_t bytes,
                             float* values, size_t count) {
  return protect([&] {
    auto kind = checked(type, Type::i8);
    require(bytes == detail::multiply(element_bytes(kind), count), Code::invalid_shape,
            "decoded scalar count differs from byte count");
    array(values, count);
    if (count) {
      const auto data = decode(kind, input, bytes);
      std::memcpy(values, data.data(), count * sizeof(float));
    }
  });
}

namespace aigpu::ccl::capi {

aigpuCclStep Cursor::next() const {
  const auto rank = participant.rank();
  if (participant.ready()) {
    return {AIGPU_CCL_FINISH, every_rank, SIZE_MAX, plan.output(rank).bytes()};
  }
  const auto event = participant.next();
  const auto& transfer = plan.plan().transfers()[event];
  const auto bytes = plan.plan().segments()[transfer.segment].wire_bytes;
  if (transfer.source == rank) {
    return {AIGPU_CCL_SEND, transfer.destination, event, bytes};
  }
  return {AIGPU_CCL_RECEIVE, transfer.source, event, bytes};
}

} // namespace aigpu::ccl::capi

aigpuCclStatus aigpuCclBegin(aigpuCclPlan plan, uint32_t rank, const void* input, size_t bytes,
                            aigpuCclParticipant* participant) {
  return protect([&] {
    auto& destination = required(participant);
    auto program = lookup<TensorPlan>(plan);
    auto cursor = std::make_shared<Cursor>(std::move(program), rank, Input{input, bytes});
    destination = publish(std::move(cursor));
  });
}

aigpuCclStatus aigpuCclNext(aigpuCclParticipant participant, aigpuCclStep* step) {
  return with_cursor(participant, [&](Cursor& cursor) {
    required(step) = cursor.next();
  });
}

aigpuCclStatus aigpuCclSend(aigpuCclParticipant participant, size_t event,
                           void* output, size_t bytes) {
  return with_cursor(participant, [&](Cursor& cursor) {
    const auto expected = cursor.next();
    require(expected.direction == AIGPU_CCL_SEND && expected.event == event,
            Code::invalid_order, "unexpected send event");
    require(expected.bytes == bytes, Code::invalid_shape, "incorrect send extent");
    detail::end_address(output, bytes);
    auto payload = cursor.participant.send(event);
    std::memcpy(output, payload.data, bytes);
  });
}

aigpuCclStatus aigpuCclReceive(aigpuCclParticipant participant, size_t event,
                              const void* input, size_t bytes) {
  return with_cursor(participant, [&](Cursor& cursor) {
    cursor.participant.receive(event, {input, bytes});
  });
}

aigpuCclStatus aigpuCclFinish(aigpuCclParticipant participant, void* output, size_t bytes,
                             size_t* saturated) {
  return with_cursor(participant, [&](Cursor& cursor) {
    const auto expected = cursor.next();
    require(expected.direction == AIGPU_CCL_FINISH, Code::invalid_order,
            "cannot finish while operations are pending");
    require(expected.bytes == bytes, Code::invalid_shape, "incorrect output extent");
    if (saturated) {
      array(saturated, 1);
    }
    disjoint(saturated, output, bytes);
    auto result = cursor.participant.finish();
    if (bytes) {
      std::memcpy(output, result.bytes.data(), bytes);
    }
    if (saturated) {
      *saturated = result.saturated;
    }
  });
}
