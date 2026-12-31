// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "admission.hpp"
#include "audit.hpp"
#include "gate.hpp"
#include "permutation.hpp"

namespace aigpu::moe {

enum class Phase : uint8_t {
  validate,
  gate,
  admit,
  prefix,
  assign,
  reverse,
  audit,
  complete
};

struct Report {
  Status status = Status::ok;
  Phase phase = Phase::validate;
  size_t launches = 0;
  Metrics metrics;

  bool success() const {
    return status == Status::ok && phase == Phase::complete;
  }
};

struct Host {
  size_t workers = 1;

  template <typename Operation>
  Status run(const Operation& operation, Metrics& metrics) const {
    return tensor::run_host(operation, workers, metrics);
  }
};

/// Execute one routing transaction. Descriptor failures are checked up
/// front. On any failed phase, discard the incomplete workspace contents.
struct Routing {
  Inputs input;
  Workspace workspace;

  Status check() const {
    return Gate{input, workspace}.check();
  }

  template <typename Runner>
  Report run(Runner& runner, bool audit = false) const {
    Report result;
    result.status = check();
    if (result.status != Status::ok) {
      return result;
    }
    auto step = [&](Phase phase, const auto& operation) {
      result.phase = phase;
      ++result.launches;
      Metrics metrics;
      result.status = runner.run(operation, metrics);
      if (result.status == Status::ok) {
        result.status = result.metrics.add(metrics);
      }
      return result.status == Status::ok;
    };
    if (step(Phase::gate, Gate{input, workspace})
        && step(Phase::admit, Admit{workspace})
        && step(Phase::prefix, Prefix{workspace.tape})
        && step(Phase::assign, Assign{workspace})
        && step(Phase::reverse, Reverse{workspace})
        && (!audit || step(Phase::audit, Audit{workspace.tape.map}))) {
      result.phase = Phase::complete;
    }
    return result;
  }
};

} // namespace aigpu::moe
