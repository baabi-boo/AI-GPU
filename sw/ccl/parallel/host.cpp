// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"
#include <aigpu_dnn/ffn/runner.hpp>

#include <cmath>

namespace aigpu::ccl::mlp {
namespace detail {
namespace {

struct Host {
  std::size_t workers;
  std::size_t stores = 0;

  template <typename Operation>
  blas::device::Outcome run(const Operation& operation) {
    tensor::Metrics metrics;
    check(tensor::run_host(operation, std::min(workers, operation.tasks()), metrics),
          ffn::invocation(operation).entry);
    stores = add(stores, static_cast<std::size_t>(metrics.elements));
    return {};
  }
};

kernels::Buffer locate(Input input) {
  if (!input.bytes) {
    return {};
  }
  return {reinterpret_cast<std::uintptr_t>(input.data), input.bytes};
}

ffn::Data connect(const ffn::Plan& plan, const Inputs& inputs, std::vector<double>& work,
                  Floats& staging) {
  ffn::Data data{plan.model()};
  auto scratch = locate({work.data(), plan.workspace()});
  auto output = locate({staging.data(), plan.staging()});
  for (std::size_t i = 0; i < ffn::Schema::outputs; ++i) {
    check(plan.locate(scratch, 0, i, data.planes[i]), "host FFN scratch layout");
  }
  for (std::size_t i = ffn::Schema::outputs; i < ffn::Schema::inputs; ++i) {
    check(plan.locate(output, ffn::Schema::outputs, i, data.planes[i]), "host FFN output layout");
  }
  for (std::size_t i = 0; i < source_count; ++i) {
    data.planes[source_slot(i)] = locate(source(inputs, i));
  }
  check(data.check(), "host FFN frame");
  return data;
}

Outputs extract(const ffn::Plan& plan, const Floats& staging) {
  invariant(std::all_of(staging.begin(), staging.end(), [](float value) {
    return std::isfinite(value);
  }), "unwritten or nonfinite FFN result");
  Outputs outputs;
  for (std::size_t i = 0; i < destination_count; ++i) {
    const auto part = plan.section(destination_slot(i));
    if (part.bytes) {
      auto begin = staging.begin() + (part.offset - plan.workspace()) / sizeof(float);
      destination(outputs, i).assign(begin, begin + part.bytes / sizeof(float));
    }
  }
  return outputs;
}

} // namespace

Outputs evaluate(const ffn::Plan& plan, const Inputs& inputs, std::uint32_t workers) {
  require(workers, Code::invalid_argument, "host FFN requires at least one logical worker");
  std::vector<double> work(plan.workspace() / sizeof(double));
  Floats staging(plan.staging() / sizeof(float), std::numeric_limits<float>::quiet_NaN());
  const auto data = connect(plan, inputs, work, staging);
  Host backend{workers};
  const auto outcome = ffn::execute(backend, data);
  invariant(outcome.success() && backend.stores == staging.size(), "incomplete host FFN output");
  return extract(plan, staging);
}

} // namespace detail

Outputs Model::reference(const Inputs& full, std::size_t frame_bytes, std::uint32_t workers) const {
  const auto& plan = checked().full;
  detail::require(plan.capacity() <= frame_bytes, Code::resource_limit,
                  "dense FFN reference exceeds frame budget");
  detail::validate(plan, full);
  return detail::evaluate(plan, full, workers);
}

HostResult Model::host(const transport::Communicator& comm, const Inputs& local,
                       transport::Call call, std::uint32_t workers) const {
  detail::Protocol protocol(comm, call);
  const auto& schedule = checked();
  const auto& partition = protocol.agree(schedule, local, detail::Backend::host);
  auto tensors = detail::evaluate(partition.plan, local, workers);
  auto partials = detail::pack(schedule.reduction, tensors);
  auto outcome = comm.execute(schedule.reduction.program,
                              {partials.data(), schedule.reduction.bytes}, protocol.remaining());
  detail::publish(schedule.reduction, outcome.local, tensors);
  return {std::move(tensors), protocol.finish(outcome.report, outcome.global)};
}

} // namespace aigpu::ccl::mlp
