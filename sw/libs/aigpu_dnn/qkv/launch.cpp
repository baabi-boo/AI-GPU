// SPDX-License-Identifier: Apache-2.0
#include "launch.hpp"
#include "plan.hpp"
#include "runner.hpp"

#include <vector>

namespace aigpu::dnn::qkv::native {
namespace {

Outcome checked(Status status, Stage stage = Stage::validate) {
  return status == Status::ok ? Outcome{} : Outcome{status, stage};
}

template <typename T>
Buffer location(std::vector<T>& vector) {
  if (vector.empty()) {
    return {};
  }
  return {reinterpret_cast<uintptr_t>(vector.data()), vector.size() * sizeof(T)};
}

/// Keep the table as typed cosine/sine pairs on the host. Inputs
/// other than the table are borrowed directly for the call.
class Workspace {
public:
  Status prepare(const Binding& bound, Storage& result) {
    const auto& plan = bound.plan();
    if (!plan.ready()) {
      return Status::wrong_order;
    }
    Storage data{plan.geometry()};
    for (size_t i = Input; i < Slots; ++i) {
      data.planes[i] = bound.source(i);
    }
    auto coefficients = data.planes[Rotary].as<const float>();
    table_.resize(coefficients.size / 2);
    for (size_t i = 0; i < table_.size(); ++i) {
      table_[i] = {coefficients[2 * i], coefficients[2 * i + 1]};
    }
    data.planes[Rotary] = location(table_);
    normals_.resize(count(data.geometry, NormalTape));
    deltas_.resize(count(data.geometry, DeltaTape));
    starts_.resize(count(data.geometry, Starts));
    order_.resize(count(data.geometry, Permutation));
    staging_.resize(plan.sizes().staging_bytes / sizeof(float));
    data.planes[NormalTape] = location(normals_);
    data.planes[DeltaTape] = location(deltas_);
    data.planes[Starts] = location(starts_);
    data.planes[Permutation] = location(order_);
    for (size_t i = Query; i < Input; ++i) {
      if (plan.section(i).bytes) {
        Status status = plan.result_slice(i, staging(), data.planes[i]);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    Status status = data.check();
    if (status != Status::ok) {
      return status;
    }
    if (data.geometry.wants(AIGPU_QKV_D_ROTARY)) {
      PositionIndex index;
      status = PositionIndex::open(data, index);
      if (status == Status::ok) {
        status = index.build();
      }
    } else {
      for (size_t t = 0; t < data.geometry.tokens(); ++t) {
        bool active;
        uint32_t position;
        status = data.active(t, active);
        if (status == Status::ok && active) {
          status = data.position(t, position);
        }
        if (status != Status::ok) {
          break;
        }
      }
    }
    if (status == Status::ok) {
      result = data;
    }
    return status;
  }

  Buffer staging() {
    return location(staging_);
  }

private:
  std::vector<flash::Coefficients> table_;
  std::vector<Normal> normals_;
  std::vector<Delta> deltas_;
  std::vector<uint32_t> starts_;
  std::vector<uint32_t> order_;
  std::vector<float> staging_;
};

template <typename Backend>
Outcome execute(Backend& backend, const Storage& data) {
  const auto& g = data.geometry;
  Outcome outcome = backend.run(HeadPass{data});
  if (outcome.success() && g.has_pullback()) {
    outcome = backend.run(HeadPass{data, 1});
  }
  if (outcome.success() && g.wants(AIGPU_QKV_D_BIAS)) {
    outcome = backend.run(BiasGradient{data});
  }
  if (outcome.success() && (g.has_affine_gradient(Stream::query) || g.has_affine_gradient(Stream::key))) {
    outcome = backend.run(AffineGradient{data});
  }
  if (outcome.success() && g.wants(AIGPU_QKV_D_ROTARY)) {
    outcome = backend.run(RotaryGradient{data});
  }
  return outcome;
}

class Host {
public:
  explicit Host(uint32_t workers)
      : workers_(workers) {}

  Outcome evaluate(const Plan&, const Storage& host, Buffer) {
    return execute(*this, host);
  }

  template <typename Operation>
  Outcome run(const Operation& op) {
    Metrics metrics;
    size_t workers = kernels::minimum<size_t>(workers_, op.tasks());
    return checked(tensor::run_host(op, workers, metrics), invocation(op).stage);
  }

private:
  uint32_t workers_;
};

class Device {
public:
  explicit Device(Engine& engine)
      : engine_(engine) {}

  Outcome evaluate(const Plan& plan, const Storage& host, Buffer staging) {
    blas::wmma::detail::Allocation allocation;
    Outcome outcome = allocation.allocate(engine_.context(), plan.sizes().device_bytes);
    if (!outcome.success()) {
      return outcome;
    }
    Storage resident;
    Status status = plan.device(allocation.buffer(), resident);
    if (status != Status::ok) {
      return checked(status, Stage::address);
    }
    for (size_t i = 0; i < Slots; ++i) {
      auto section = plan.section(i);
      if (!section.bytes || !uploaded(i)) {
        continue;
      }
      auto source = host.planes[i].as<const uint8_t>();
      outcome = allocation.write(engine_.context(), section.offset, source.data,
                                   section.bytes, Stage::upload);
      if (!outcome.success()) {
        return outcome;
      }
    }
    outcome = execute(engine_, resident);
    if (!outcome.success()) {
      return outcome;
    }
    auto region = plan.destination_region();
    auto target = staging.as<uint8_t>();
    if (region.bytes != target.size) {
      return {Status::incomplete, Stage::read_results};
    }
    return allocation.read(engine_.context(), region.offset, target.data, region.bytes,
                           Stage::read_results);
  }

private:
  Engine& engine_;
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
  Binding bound;
  status = Binding::connect(plan, arrays, bound);
  Workspace workspace;
  Storage host;
  if (status == Status::ok) {
    status = workspace.prepare(bound, host);
  }
  if (status != Status::ok) {
    return checked(status);
  }
  Outcome outcome = backend.evaluate(plan, host, workspace.staging());
  if (!outcome.success()) {
    return outcome;
  }
  return checked(bound.publish(workspace.staging()), Stage::publish);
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

} // namespace aigpu::dnn::qkv::native
