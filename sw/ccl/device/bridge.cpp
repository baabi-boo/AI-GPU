// SPDX-License-Identifier: Apache-2.0
#include <aigpu/ccl/resident.hpp>
#include <aigpu/ccl/detail/value.hpp>
#include <aigpu/collective.hpp>
#include "../src/common.hpp"

namespace aigpu::ccl::resident {
namespace {

using ccl::detail::require;

void write(const Counters& counters, std::uint8_t* output) {
  const auto& work = counters.work;
  wire::store(output, 8, work.pack_elements);
  wire::store(output + 8, 8, work.accept_elements);
  wire::store(output + 16, 8, work.combine_elements);
  wire::store(output + 24, 8, work.publish_elements);
  wire::store(output + 32, 8, work.launches);
  wire::store(output + 40, 8, work.send_packets);
  wire::store(output + 48, 8, work.receive_packets);
  wire::store(output + 56, 8, work.download_bytes);
  wire::store(output + 64, 8, work.upload_bytes);
  wire::store(output + 72, 8, counters.profiled);
  wire::store(output + 80, 8, counters.launch_ns);
}

std::size_t extent(const Bytes& data, std::size_t offset) {
  const auto value = wire::load(data.data() + offset, 8);
  require(value <= SIZE_MAX, Code::overflow, "resident counter exceeds host extent");
  return static_cast<std::size_t>(value);
}

} // namespace

Counters Counters::read(const Bytes& data) {
  require(data.size() == bytes, Code::invalid_shape, "resident counter size mismatch");
  Work work{extent(data, 0), extent(data, 8), extent(data, 16), extent(data, 24),
            extent(data, 32), extent(data, 40), extent(data, 48), extent(data, 56),
            extent(data, 64)};
  const auto profiled = wire::load(data.data() + 72, 8);
  const auto duration = wire::load(data.data() + 80, 8);
  require(profiled <= 1 && (profiled || !duration), Code::corrupt_message,
          "inconsistent resident profiling record");
  return {work, profiled != 0, duration};
}

b2::Command Engine::command(const native::Bridge& bridge, transport::Communicator comm,
                            RankPlan plan, native::Buffer input, native::Buffer output,
                            transport::Call call, b2::Buffer counters) const {
  require(comm.rank() == plan.rank() && comm.size() == plan.program().tensor().layout().ranks(),
          Code::invalid_rank, "resident plan belongs to a different group");
  require(call.timeout.count() > 0 && call.timeout <= std::chrono::hours(24),
          Code::invalid_argument, "invalid resident command timeout");
  require(input.size() == plan.workspace().input && output.size() == plan.workspace().output,
          Code::invalid_shape, "invalid resident command operand extent");
  std::vector<b2::Use> host;
  if (counters.size()) {
    require(counters.size() == Counters::bytes, Code::invalid_shape,
            "invalid resident command counter extent");
    host.push_back({std::move(counters), b2::Mode::write});
  }
  std::vector<native::Binding> device;
  if (input.size()) {
    device.push_back({input, b2::Mode::read});
  }
  if (output.size()) {
    device.push_back({output, b2::Mode::write});
  }
  const auto operation = name(plan.program().tensor().request().operation);
  const auto label = "aigpuCCL resident rank " + std::to_string(plan.rank()) + " " + operation;
  return bridge.sequence(label, std::move(host), std::move(device),
                         [engine = *this, comm = std::move(comm), plan = std::move(plan),
                          input = std::move(input), output = std::move(output), call]
                         (const native::Queue& queue, b2::Arguments& args) {
    try {
      const auto result = engine.run(queue, comm, plan, input, call);
      if (output.size()) {
        queue.copy(output, result.output).wait();
      }
      if (args.count()) {
        write(result.counters, args.write(0));
      }
    } catch (const Error& error) {
      throw b2::Error(b2::collective_status(error.code()), error.what());
    }
  });
}

} // namespace aigpu::ccl::resident
