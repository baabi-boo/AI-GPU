// SPDX-License-Identifier: Apache-2.0
#include "connection.hpp"

using namespace aigpu::ccl;
using namespace aigpu::ccl::capi;

aigpuCclStatus aigpuCclPrepare(aigpuCclPlan plan, size_t max_bytes, aigpuCclProgram* program) {
  return protect([&] {
    auto& output = required(program);
    const auto limit = max_bytes ? max_bytes : transport::Limits{}.agreement_bytes;
    output = publish(transport::Program::prepare(lookup<TensorPlan>(plan), limit));
  });
}

aigpuCclStatus aigpuCclGetProgram(aigpuCclProgram program, aigpuCclProgramInfo* info) {
  return protect([&] {
    const auto prepared = lookup<transport::Program>(program);
    required(info) = {prepared.tensor().layout().ranks(), prepared.agreement_bytes(),
                      prepared.largest_packet()};
  });
}

aigpuCclStatus aigpuCclExecuteRank(aigpuCclComm handle, aigpuCclProgram program,
                                   const aigpuCclBinding* binding, const aigpuCclCall* call,
                                   aigpuCclOutcome* outcome) {
  return connected(handle, [&](const auto& comm) {
    const auto prepared = lookup<transport::Program>(program);
    const auto& tensor = prepared.tensor();
    const auto rank = comm.rank();
    require(comm.size() == tensor.layout().ranks(), Code::invalid_rank,
            "collective program and communicator have different sizes");
    const auto buffers = required(binding);
    require(buffers.input_bytes == tensor.input(rank).bytes()
            && buffers.output_bytes == tensor.output(rank).bytes(),
            Code::invalid_shape, "incorrect collective rank input or output extent");
    optional_record(outcome);
    disjoint(outcome, buffers.input, buffers.input_bytes);
    disjoint(outcome, buffers.output, buffers.output_bytes);
    const auto result = comm.execute(prepared, {buffers.input, buffers.input_bytes}, parameters(call));
    const auto& stats = result.global;
    detail::invariant(result.local.bytes.size() == buffers.output_bytes,
                      "collective result extent mismatch");
    if (buffers.output_bytes) {
      std::memcpy(buffers.output, result.local.bytes.data(), buffers.output_bytes);
    }
    if (outcome) {
      *outcome = {result.local.saturated,
                  {stats.transfers, stats.combined_elements, stats.saturated_elements,
                   stats.payload_bytes},
                  report(result.report)};
    }
  });
}
