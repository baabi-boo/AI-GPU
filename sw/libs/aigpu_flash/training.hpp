// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "parameters.hpp"
#include "split.hpp"

namespace aigpu::flash {

/// All requested gradient outputs can use independent encodings.
struct Leaves {
  Tensor queries;
  Tensor keys;
  Tensor values;
  Tensor bias;
  Tensor heads;
  Tensor shared;

  bool parameters() const {
    return !heads.absent() || !shared.absent();
  }

  bool kv() const {
    return !keys.absent() || !values.absent();
  }

  Status count(size_t& result) const {
    const Tensor* outputs[] = {&queries, &keys, &values, &bias, &heads, &shared};
    size_t total = 0;
    for (size_t i = 0; i < sizeof(outputs) / sizeof(*outputs); ++i) {
      const auto& current = *outputs[i];
      if (current.absent()) {
        continue;
      }
      Status status = current.check(Access::writable);
      if (status != Status::ok) {
        return status;
      }
      for (size_t j = 0; j < i; ++j) {
        if (current.overlaps(*outputs[j])) {
          return Status::overlap;
        }
      }
      if (!kernels::checked_add(total, current.elements(), total)) {
        return Status::overflow;
      }
    }
    if (!total) {
      return Status::invalid_argument;
    }
    result = total;
    return Status::ok;
  }

  bool overlaps(Region region) const {
    return queries.overlaps(region) || keys.overlaps(region) || values.overlaps(region)
        || bias.overlaps(region) || heads.overlaps(region) || shared.overlaps(region);
  }
};

/// The tape and backward scratch are independent so inference can omit
/// both, and a single forward can feed multiple backward passes.
struct TrainingStorage {
  Buffer state;
  Buffer corrections;
  Buffer contributions;

  struct Size {
    size_t state;
    size_t corrections;
    size_t contributions;
    size_t total;
  };

  static Status capacity(const Geometry& grid, bool parameters, Size& output) {
    Status status = grid.check();
    if (status != Status::ok) {
      return status;
    }
    Size size{};
    if (!kernels::checked_mul(grid.query_rows(), sizeof(Record), size.state)
        || !kernels::checked_mul(grid.query_rows(), sizeof(Correction), size.corrections)
        || (parameters && !kernels::checked_mul(grid.heads, sizeof(Contribution), size.contributions))
        || !kernels::checked_add(size.state, size.corrections, size.total)
        || !kernels::checked_add(size.total, size.contributions, size.total)
        || size.total > PTRDIFF_MAX) {
      return Status::overflow;
    }
    output = size;
    return Status::ok;
  }

  static Status bind(Buffer allocation, const Geometry& grid, bool parameters,
                     TrainingStorage& output) {
    Size bytes;
    Status status = capacity(grid, parameters, bytes);
    if (status != Status::ok) {
      return status;
    }
    status = allocation.check(bytes.total, alignof(Record));
    if (status != Status::ok) {
      return status;
    }
    TrainingStorage slots;
    status = allocation.subrange(0, bytes.state, slots.state);
    if (status != Status::ok) {
      return status;
    }
    status = allocation.subrange(bytes.state, bytes.corrections, slots.corrections);
    if (status != Status::ok) {
      return status;
    }
    if (parameters) {
      status = allocation.subrange(bytes.state + bytes.corrections, bytes.contributions,
                                   slots.contributions);
      if (status != Status::ok) {
        return status;
      }
    }
    output = slots;
    return Status::ok;
  }

  bool overlaps(Region region) const {
    return state.region().overlaps(region) || corrections.region().overlaps(region)
        || contributions.region().overlaps(region);
  }
};

enum class Step : uint8_t {
  validate,
  partial,
  combine,
  attention,
  prepare,
  query,
  key_value,
  bias,
  parameters,
  publish,
  complete
};

struct Report {
  Status status = Status::ok;
  Step step = Step::validate;
  Metrics metrics;
  size_t launches = 0;

  bool success() const {
    return status == Status::ok && step == Step::complete;
  }

  template <typename Runner, typename Operation>
  bool submit(Runner& runner, Step phase, const Operation& operation) {
    step = phase;
    Metrics result;
    status = runner.run(operation, result);
    if (status != Status::ok) {
      return false;
    }
    ++launches;
    status = metrics.add(result);
    return status == Status::ok;
  }

  void finish(size_t expected) {
    if (metrics.elements != expected) {
      status = Status::incomplete;
      return;
    }
    step = Step::complete;
  }
};

struct Host {
  size_t workers;

  template <typename Operation>
  Status run(const Operation& operation, Metrics& metrics) const {
    return tensor::run_host(operation, workers, metrics);
  }
};

/// Inference uses the direct path unless the caller explicitly supplies
/// a partition table. Both steps are validated before a split launch.
template <typename Runner, typename Source>
inline Report forward(Runner& runner, const Forward<Source>& operation,
                      const Partitions* scratch = nullptr) {
  Report report;
  report.status = operation.check();
  if (report.status != Status::ok) {
    return report;
  }
  if (scratch) {
    PartialForward<Source> partial;
    Combine merge;
    report.status = decompose(operation, *scratch, partial, merge);
    if (report.status != Status::ok
        || !report.submit(runner, Step::partial, partial)
        || !report.submit(runner, Step::combine, merge)) {
      return report;
    }
  } else if (!report.submit(runner, Step::attention, operation)) {
    return report;
  }
  report.finish(operation.elements());
  return report;
}

struct Backward {
  Prepare preparation;
  Leaves output;
  Buffer contributions;

  QueryGradient query() const {
    return {preparation, output.queries};
  }

  KeyValueGradient key_value() const {
    return {preparation, output.keys, output.values};
  }

  BiasGradient bias() const {
    return {preparation, output.bias};
  }

  ParameterGradient parameters() const {
    return {{preparation, contributions}, output.heads, output.shared};
  }

  Status check(size_t& cells) const {
    Status status = preparation.check();
    if (status != Status::ok) {
      return status;
    }
    status = output.count(cells);
    if (status != Status::ok) {
      return status;
    }
    if (!output.queries.absent()) {
      status = query().check();
      if (status != Status::ok) {
        return status;
      }
    }
    if (output.kv()) {
      status = key_value().check();
      if (status != Status::ok) {
        return status;
      }
    }
    if (!output.bias.absent()) {
      status = bias().check();
      if (status != Status::ok) {
        return status;
      }
    }
    if (!output.parameters()) {
      return contributions.absent() ? Status::ok : Status::invalid_argument;
    }
    status = parameters().check();
    if (status != Status::ok) {
      return status;
    }
    return output.overlaps(contributions.region()) ? Status::overlap : Status::ok;
  }

  template <typename Runner>
  Report run(Runner& runner) const {
    Report report;
    size_t cells;
    report.status = check(cells);
    if (report.status != Status::ok || !report.submit(runner, Step::prepare, preparation)) {
      return report;
    }
    if (!output.queries.absent() && !report.submit(runner, Step::query, query())) {
      return report;
    }
    if (output.kv() && !report.submit(runner, Step::key_value, key_value())) {
      return report;
    }
    if (!output.bias.absent() && !report.submit(runner, Step::bias, bias())) {
      return report;
    }
    if (output.parameters()) {
      ParameterGradient params = parameters();
      if (!report.submit(runner, Step::parameters, params.input)
          || !report.submit(runner, Step::publish, params)) {
        return report;
      }
    }
    report.finish(cells);
    return report;
  }
};

/// A tape references the original descriptors and their borrowed data.
/// Replacing a forward invalidates the previous tape even if it fails.
class Training {
public:
  bool ready() const {
    return attached_;
  }

  uint64_t generation() const {
    return attached_ ? input_.rules.generation : 0;
  }

  void reset() {
    attached_ = false;
    input_ = {};
    storage_ = {};
    pass_ = 0;
  }

  template <typename Runner>
  Report record(Runner& runner, const Dense& input, const Tensor& output,
                const TrainingStorage& storage, const Partitions* scratch = nullptr) {
    reset();
    Report report;
    Attention operation{input, output, storage.state};
    report.status = validate(operation, storage, scratch);
    if (report.status != Status::ok) {
      return report;
    }
    report = forward(runner, operation, scratch);
    if (report.success()) {
      input_ = input;
      storage_ = storage;
      attached_ = true;
    }
    return report;
  }

  template <typename Runner>
  Report backward(Runner& runner, const Tensor& upstream, const Leaves& output,
                  const Tensor& d_log_partition = {}, const Tensor& d_entropy = {}) {
    Report report;
    if (!attached_) {
      report.status = Status::incomplete;
      return report;
    }
    if (pass_ == UINT64_MAX) {
      report.status = Status::overflow;
      return report;
    }
    if (output.overlaps(storage_.contributions.region())
        || upstream.overlaps(storage_.contributions.region())
        || d_log_partition.overlaps(storage_.contributions.region())
        || d_entropy.overlaps(storage_.contributions.region())) {
      report.status = Status::overlap;
      return report;
    }
    Reverse reverse{input_, upstream, storage_.state, d_log_partition, d_entropy, ++pass_};
    Backward operation{{reverse, storage_.corrections}, output,
                       output.parameters() ? storage_.contributions : Buffer{}};
    return operation.run(runner);
  }

private:
  Dense input_;
  TrainingStorage storage_;
  uint64_t pass_ = 0;
  bool attached_ = false;

  static Status validate(const Attention& operation, const TrainingStorage& storage,
                         const Partitions* scratch) {
    Status status = operation.check();
    if (status != Status::ok) {
      return status;
    }
    const auto& grid = operation.input.rules.grid();
    status = records<Record>(storage.state, grid.query_rows());
    if (status != Status::ok) {
      return status;
    }
    status = records<Correction>(storage.corrections, grid.query_rows());
    if (status != Status::ok) {
      return status;
    }
    status = records<Contribution>(storage.contributions, grid.heads, true);
    if (status != Status::ok) {
      return status;
    }
    if (operation.overlaps(storage.corrections.region())
        || operation.overlaps(storage.contributions.region())
        || storage.corrections.region().overlaps(storage.contributions.region())) {
      return Status::overlap;
    }
    if (scratch && (scratch->overlaps(storage.corrections.region())
        || scratch->overlaps(storage.contributions.region()))) {
      return Status::overlap;
    }
    return Status::ok;
  }
};

} // namespace aigpu::flash
