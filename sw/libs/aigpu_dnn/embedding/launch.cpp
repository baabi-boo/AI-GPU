// SPDX-License-Identifier: Apache-2.0
#include "launch.hpp"
#include "program.hpp"
#include "runner.hpp"
#include "workspace.hpp"

namespace aigpu::dnn::embedding::native {
namespace {

Outcome checked(Status status, Stage stage = Stage::validate) {
  return status == Status::ok ? Outcome{} : Outcome{status, stage};
}

class Host {
public:
  explicit Host(uint32_t workers)
      : workers_(workers) {}

  Outcome execute(const Plan& plan, Views locations, Cardinality count) {
    Program program;
    Status status = Program::build(plan, count, locations, program);
    if (status != Status::ok) {
      return checked(status);
    }
    return checked(program.execute(*this), Stage::reduce);
  }

  template <typename Operation>
  Status run(const Operation& operation) const {
    Metrics metrics;
    size_t workers = kernels::minimum<size_t>(workers_, operation.tasks());
    return tensor::run_host(operation, workers, metrics);
  }

private:
  uint32_t workers_;
};

class Device {
public:
  explicit Device(Engine& engine)
      : engine_(engine) {}

  Outcome execute(const Plan& plan, Views host, Cardinality count) {
    blas::wmma::detail::Allocation allocation;
    if (plan.sizes().device_bytes) {
      Outcome outcome = allocation.allocate(engine_.context(), plan.sizes().device_bytes);
      if (!outcome.success()) {
        return outcome;
      }
    }
    Views resident;
    Status status = plan.device_views(allocation.buffer(), resident);
    Program program;
    if (status == Status::ok) {
      status = Program::build(plan, count, resident, program);
    }
    if (status != Status::ok) {
      return checked(status, Stage::address);
    }
    for (size_t i = 0; i < sections; ++i) {
      auto section = plan.address(i);
      if (!section.bytes || !plan.upload(i)) {
        continue;
      }
      auto data = host.records[i].as<const uint8_t>();
      if (data.size != section.bytes) {
        return {Status::incomplete, Stage::upload};
      }
      Outcome outcome = allocation.write(engine_.context(), section.start, data.data, section.bytes,
                                          Stage::upload);
      if (!outcome.success()) {
        return outcome;
      }
    }
    status = program.execute(*this);
    if (!last_.success()) {
      return last_;
    }
    if (status != Status::ok) {
      return checked(status);
    }
    for (size_t i = 0; i < sections; ++i) {
      auto section = plan.address(i);
      if (!section.bytes || !plan.readback(i)) {
        continue;
      }
      auto data = host.records[i].as<uint8_t>();
      if (data.size != section.bytes) {
        return {Status::incomplete, Stage::read_results};
      }
      Outcome outcome = allocation.read(engine_.context(), section.start, data.data, section.bytes,
                                         Stage::read_results);
      if (!outcome.success()) {
        return outcome;
      }
    }
    return {};
  }

  template <typename Operation>
  Status run(const Operation& operation) {
    last_ = engine_.run(operation);
    return last_.status;
  }

private:
  Engine& engine_;
  Outcome last_;
};

template <typename Backend>
Outcome evaluate(Backend& backend, uint64_t budget, const Configuration& config, Arrays arrays) {
  Plan plan;
  Status status = Plan::build(config, plan);
  if (status != Status::ok) {
    return checked(status);
  }
  if (plan.sizes().device_bytes > budget) {
    return {Status::insufficient_storage, Stage::allocate};
  }
  Workspace workspace;
  status = Workspace::prepare(plan, arrays, workspace);
  if (status != Status::ok) {
    return checked(status);
  }
  Outcome outcome = backend.execute(plan, workspace.views(), workspace.count());
  if (!outcome.success()) {
    return outcome;
  }
  return checked(workspace.publish(), Stage::publish);
}

} // namespace

Outcome requirements(const Configuration& config, Sizes& sizes) {
  Plan plan;
  Status status = Plan::build(config, plan);
  if (status == Status::ok) {
    sizes = plan.sizes();
  }
  return checked(status);
}

Outcome host(const Configuration& config, Arrays arrays, uint32_t workers) {
  if (!workers) {
    return {Status::invalid_argument, Stage::validate};
  }
  Host backend(workers);
  return evaluate(backend, UINT64_MAX, config, arrays);
}

Outcome run(Engine& engine, uint64_t budget, const Configuration& config, Arrays arrays) {
  Device backend(engine);
  return evaluate(backend, budget, config, arrays);
}

} // namespace aigpu::dnn::embedding::native
