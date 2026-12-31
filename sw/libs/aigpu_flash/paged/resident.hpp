// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "metadata.hpp"
#include "session.hpp"

namespace aigpu::flash::paged {

/// One synchronous, metrics-enabled Vortex2 execution context. Metadata
/// is owned by the session. The engine and physical KV tensors must
/// outlive the session, including any staged but undecided proposal.
class Resident {
public:
  using Mirror = Metadata;

  Resident() = default;

  explicit Resident(Engine& engine)
      : engine_(&engine) {}

  Status mirror(const Snapshot& snapshot, Mirror& output) {
    if (!ready()) {
      return record({Status::invalid_argument, Stage::validate});
    }
    Table table = snapshot.table();
    return record(Metadata::upload(*engine_, snapshot.batch(), &table, output));
  }

  View view(const Snapshot& snapshot, const Mirror& mirror, Pair cache) const {
    if (!ready() || !mirror.matches(*engine_) || mirror.table().epoch != snapshot.epoch()) {
      return {};
    }
    return {mirror.batch(), mirror.table(), cache};
  }

  Status apply(const Apply& operation, Metrics& metrics) {
    if (!ready()) {
      return record({Status::invalid_argument, Stage::validate});
    }
    const auto& host = operation.schedule;
    Status status = host.validate();
    if (status != Status::ok) {
      return record({status, Stage::validate});
    }
    size_t leases;
    size_t commands;
    size_t bytes;
    if (!kernels::checked_mul(host.pool.pages, sizeof(Lease), leases)
        || !kernels::checked_mul(host.count, sizeof(Move), commands)
        || !kernels::checked_add(leases, commands, bytes)
        || bytes > PTRDIFF_MAX) {
      return record({Status::overflow, Stage::allocate});
    }
    blas::wmma::detail::Allocation storage;
    Outcome outcome = storage.allocate(engine_->context(), bytes);
    if (!outcome.success()) {
      return record(outcome);
    }
    Apply device = operation;
    auto& destination = device.schedule;
    status = storage.buffer().subrange(0, leases, destination.leases);
    if (status == Status::ok) {
      status = storage.buffer().subrange(leases, commands, destination.moves);
    }
    if (status == Status::ok) {
      status = device.check();
    }
    if (status != Status::ok) {
      return record({status, Stage::validate});
    }
    outcome = storage.write(engine_->context(), 0, host.leases.as<const Lease>().data,
                            leases, Stage::upload);
    if (!outcome.success()) {
      return record(outcome);
    }
    outcome = storage.write(engine_->context(), leases, host.moves.as<const Move>().data,
                            commands, Stage::upload);
    if (!outcome.success()) {
      return record(outcome);
    }
    return run(device, metrics);
  }

  template <typename Operation>
  Status run(const Operation& operation, Metrics& metrics) {
    if (!ready()) {
      return record({Status::invalid_argument, Stage::validate});
    }
    return record(engine_->run(operation, &metrics));
  }

  const Outcome& last() const & {
    return last_;
  }

  const Outcome& last() const && = delete;

private:
  Engine* engine_ = nullptr;
  Outcome last_;

  bool ready() const {
    return engine_ && engine_->context().device && engine_->collecting();
  }

  Status record(Outcome outcome) {
    last_ = outcome;
    if (!outcome.success() && outcome.status == Status::ok) {
      return Status::rejected;
    }
    return outcome.status;
  }
};

using DeviceCache = Session<Resident>;

} // namespace aigpu::flash::paged
