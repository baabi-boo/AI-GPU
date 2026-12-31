// SPDX-License-Identifier: Apache-2.0
#include <aigpu/distributed.hpp>
#include "binding.hpp"

namespace aigpu::b2 {
namespace {

using namespace collective_detail;
using ccl::transport::Call;
using ccl::transport::Communicator;
using ccl::transport::Program;

bool prepare(std::vector<Use>& uses, const Call& call, Buffer stats) {
  require(call.timeout.count() > 0 && call.timeout <= std::chrono::hours(24),
          Code::invalid_argument, "invalid collective command timeout");
  if (!stats.size()) {
    return false;
  }
  require(stats.size() == DistributedStats::bytes, Code::invalid_argument,
          "distributed statistics buffer must hold exactly one record");
  uses.push_back({std::move(stats), Mode::write});
  return true;
}

void write(Arguments& args, const ccl::Statistics& global, const ccl::transport::Report& local,
           std::uint64_t saturated) {
  auto* data = args.write(args.count() - 1);
  report(data, global);
  write_field(data + 32, local.epoch);
  write_field(data + 40, local.sequence);
  write_field(data + 48, local.tag);
  write_field(data + 56, local.elapsed_ns);
  const auto& traffic = local.traffic;
  write_field(data + 64, traffic.sent_frames);
  write_field(data + 72, traffic.received_frames);
  write_field(data + 80, traffic.sent_bytes);
  write_field(data + 88, traffic.received_bytes);
  write_field(data + 96, traffic.sent_payload);
  write_field(data + 104, traffic.received_payload);
  write_field(data + 112, traffic.send_waits);
  write_field(data + 120, traffic.receive_waits);
  write_field(data + 128, saturated);
}

template <typename Operands>
Command bind_distributed(Communicator comm, Program program, const Operands& buffers,
                         Call call, Buffer stats) {
  const auto& tensor = program.tensor();
  require(comm.size() == tensor.layout().ranks(), Code::invalid_argument,
          "communicator does not cover tensor ranks");
  std::vector<Use> uses;
  // Replays share the immutable tensor mapping. Per-call packing
  // storage stays in the worker, independent of command copies.
  auto pair = std::make_shared<const Pair>(bind_rank(tensor, comm.rank(), buffers, uses));
  const bool collect = prepare(uses, call, std::move(stats));
  std::string label = std::string("aigpuCCL rank ") + std::to_string(comm.rank())
                    + " " + name(tensor.request().operation);
  auto work = [comm = std::move(comm), program = std::move(program), pair = std::move(pair),
               call, collect](Arguments& args) {
    try {
      ccl::Bytes packed_input;
      ccl::Bytes packed_output;
      auto input = pair->input.input(args, packed_input);
      auto output = pair->output.output(args, packed_output);
      auto result = comm.execute(program, input, call);
      require(result.local.bytes.size() == output.bytes, Code::internal_error,
              "received collective extent differs from binding");
      if (output.bytes) {
        std::memcpy(output.data, result.local.bytes.data(), output.bytes);
      }
      pair->output.commit(args, packed_output);
      if (collect) {
        write(args, result.global, result.report, result.local.saturated);
      }
    } catch (const ccl::Error& error) {
      throw Error(collective_status(error.code()), error.what());
    }
  };
  return detail::Access::command(Kind::host, std::move(label), std::move(uses),
                                 std::move(work), detail::AliasPolicy::snapshot_inputs);
}

} // namespace

DistributedStats DistributedStats::read(const std::vector<std::uint8_t>& record) {
  require(record.size() == bytes, Code::invalid_argument, "incorrect distributed stats length");
  const auto* data = record.data();
  CollectiveStats totals{load_field(data), load_field(data + 8), load_field(data + 16),
                         load_field(data + 24)};
  ccl::transport::Traffic traffic{
    load_field(data + 64), load_field(data + 72), load_field(data + 80), load_field(data + 88),
    load_field(data + 96), load_field(data + 104), load_field(data + 112), load_field(data + 120)
  };
  ccl::transport::Report local{load_field(data + 32), load_field(data + 40), load_field(data + 48),
                               load_field(data + 56), traffic};
  return {totals, local, load_field(data + 128)};
}

Command distributed(Communicator comm, Program program, RankBuffers buffers, Call call,
                    Buffer stats) {
  return bind_distributed(std::move(comm), std::move(program), buffers, call, std::move(stats));
}

Command distributed_views(Communicator comm, Program program, RankTensors tensors, Call call,
                          Buffer stats) {
  return bind_distributed(std::move(comm), std::move(program), tensors, call, std::move(stats));
}

Command distributed_barrier(Communicator comm, Call call, Buffer stats) {
  std::vector<Use> uses;
  const bool collect = prepare(uses, call, std::move(stats));
  auto work = [comm = std::move(comm), call, collect](Arguments& args) {
    try {
      const auto local = comm.barrier(call);
      if (collect) {
        write(args, {}, local, 0);
      }
    } catch (const ccl::Error& error) {
      throw Error(collective_status(error.code()), error.what());
    }
  };
  return detail::Access::command(Kind::host, "aigpuCCL barrier", std::move(uses), std::move(work));
}

} // namespace aigpu::b2
