// SPDX-License-Identifier: Apache-2.0
#include "launch.hpp"
#include "plan.hpp"
#include "../runner.hpp"
#include "../../aigpu_blas/ports/execution.hpp"

#include <cstring>
#include <vector>

namespace aigpu::flash::attention {
namespace {

using Bindings = ports::Bindings<slot_count>;
using Views = ports::Views<slot_count>;
using Allocation = blas::wmma::detail::Allocation;

template <typename T>
Buffer address(const T* data, size_t size) {
  return size ? Buffer{reinterpret_cast<uintptr_t>(data), size * sizeof(T)} : Buffer{};
}

template <typename T>
Buffer address(const std::vector<T>& values) {
  return address(values.data(), values.size());
}

/// Validate the six non-tensor pointers alongside the floating-point
/// operands. Empty CSR columns are valid even with a live offset table.
class Request {
public:
  Status prepare(const Plan& plan, const aigpu_attn_arrays& arrays) {
    const auto& aux = plan.auxiliary();
    Status status = Status::ok;
    auto describe = [&](Field field, const auto* pointer) {
      size_t entries = aux.entries(field);
      if (status == Status::ok) {
        status = region(field, pointer, entries);
      }
    };
    describe(Field::sequences, arrays.sequences);
    describe(Field::rotary, arrays.rotary);
    describe(Field::mask, arrays.mask);
    describe(Field::keep, arrays.keep);
    describe(Field::offsets, arrays.offsets);
    describe(Field::columns, arrays.columns);
    if (status != Status::ok) {
      return status;
    }
    using ports::Array;
    arrays_ = arrays;
    auto& tensors = bound_.arrays;
    tensors[query] = Array::read(arrays.query);
    tensors[key] = Array::read(arrays.key);
    tensors[value] = Array::read(arrays.value);
    tensors[bias] = Array::read(arrays.bias);
    tensors[slopes] = Array::read(arrays.slopes);
    tensors[head_scales] = Array::read(arrays.head_scales);
    tensors[upstream] = Array::read(arrays.upstream);
    tensors[g_logsumexp] = Array::read(arrays.g_logsumexp);
    tensors[g_entropy] = Array::read(arrays.g_entropy);
    tensors[output] = Array::write(arrays.output);
    tensors[logsumexp] = Array::write(arrays.logsumexp);
    tensors[entropy] = Array::write(arrays.entropy);
    tensors[d_query] = Array::write(arrays.d_query);
    tensors[d_key] = Array::write(arrays.d_key);
    tensors[d_value] = Array::write(arrays.d_value);
    tensors[d_bias] = Array::write(arrays.d_bias);
    tensors[d_heads] = Array::write(arrays.d_heads);
    tensors[d_shared] = Array::write(arrays.d_shared);
    bound_.reads = {regions_, fields};
    status = plan.layout().check(bound_.arrays, bound_.reads);
    if (status != Status::ok) {
      return status;
    }
    if (arrays.head_scales) {
      for (size_t h = 0; h < plan.grid().heads; ++h) {
        float multiplier = arrays.head_scales[h];
        if (!kernels::finite(multiplier)) {
          return Status::nonfinite;
        }
        if (multiplier <= 0) {
          return Status::invalid_argument;
        }
      }
    }
    return Status::ok;
  }

  Bindings bindings() const & {
    return bound_;
  }

  aigpu_attn_arrays arrays() const {
    return arrays_;
  }

  Request() = default;
  Request(const Request&) = delete;
  Request& operator=(const Request&) = delete;

private:
  aigpu_attn_arrays arrays_{};
  Region regions_[fields]{};
  Bindings bound_{};

  template <typename T>
  Status region(Field field, const T* data, size_t count) {
    if (bool(data) != bool(count)) {
      return Status::invalid_argument;
    }
    Span<const T> view{data, count};
    Status status = view.check(count);
    if (status == Status::ok) {
      regions_[static_cast<size_t>(field)] = view.region(count);
    }
    return status;
  }
};

/// Typed host storage prevents aliasing a C sequence or an array of
/// float pairs as a kernel record. The block indices can be borrowed.
class Payload {
public:
  Status prepare(const Plan& plan, const Request& request) {
    auto arrays = request.arrays();
    const auto& aux = plan.auxiliary();
    auto grid = plan.grid();
    auto shape = plan.shape();
    size_t sequences = aux.entries(Field::sequences);
    limits_.resize(sequences);
    for (size_t i = 0; i < sequences; ++i) {
      const auto& input = arrays.sequences[i];
      auto& slot = limits_[i];
      slot = {input.queries, input.keys, input.query_origin, input.key_origin};
      Status status = slot.check(grid);
      if (status != Status::ok) {
        return status;
      }
      if (shape.rotary_features) {
        Rotary rotary;
        rotary.features = shape.rotary_features;
        rotary.first_position = shape.first_position;
        rotary.positions = shape.positions;
        if ((slot.queries && (!rotary.covers(slot.query_origin)
            || !rotary.covers(slot.query_position(slot.queries - 1))))
            || (slot.keys && (!rotary.covers(slot.key_origin)
            || !rotary.covers(slot.key_position(slot.keys - 1))))) {
          return Status::invalid_shape;
        }
      }
    }
    coefficients_.resize(aux.entries(Field::rotary) / 2);
    for (size_t i = 0; i < coefficients_.size(); ++i) {
      coefficients_[i] = {arrays.rotary[2 * i], arrays.rotary[2 * i + 1]};
      Status status = coefficients_[i].check();
      if (status != Status::ok) {
        return status;
      }
    }
    auto offsets = address(arrays.offsets, aux.entries(Field::offsets));
    auto columns = address(arrays.columns, aux.entries(Field::columns));
    BlockPattern blocks{offsets, columns, shape.query_block, shape.key_block,
                        shape.block_entries, static_cast<BlockScope>(shape.block_scope)};
    Status status = blocks.validate(grid);
    if (status == Status::ok) {
      status = encode(arrays.mask, aux.visibility(), visibility_);
    }
    if (status == Status::ok) {
      status = encode(arrays.keep, aux.keep(), keep_);
    }
    if (status == Status::ok) {
      views_ = {address(limits_), address(coefficients_), offsets, columns,
                address(visibility_), address(keep_)};
    }
    return status;
  }

  Side views() const {
    return views_;
  }

  Outcome upload(const Engine& engine, const Auxiliary& aux, Allocation& allocation, Side& output) const {
    if (!aux.bytes()) {
      output = {};
      return {};
    }
    std::vector<uint8_t> packed(aux.bytes());
    auto encode = [&](Field field, Buffer source) {
      Slice target = aux.slice(field);
      if (target.bytes != source.bytes) {
        return false;
      }
      if (target.bytes) {
        std::memcpy(packed.data() + target.offset, source.as<const uint8_t>().data, target.bytes);
      }
      return true;
    };
    if (!encode(Field::sequences, views_.sequences) || !encode(Field::rotary, views_.rotary)
        || !encode(Field::offsets, views_.offsets) || !encode(Field::columns, views_.columns)
        || !encode(Field::mask, views_.mask) || !encode(Field::keep, views_.keep)) {
      return {Status::incomplete, Stage::validate};
    }
    Outcome outcome = allocation.allocate(engine.context(), packed.size());
    if (!outcome.success()) {
      return outcome;
    }
    Status status = aux.bind(allocation.buffer(), output);
    if (status != Status::ok) {
      return {status, Stage::address};
    }
    return allocation.write(engine.context(), 0, packed.data(), packed.size(), Stage::upload);
  }

  Payload() = default;
  Payload(const Payload&) = delete;
  Payload& operator=(const Payload&) = delete;

private:
  std::vector<Sequence> limits_;
  std::vector<Coefficients> coefficients_;
  std::vector<uint8_t> visibility_;
  std::vector<uint8_t> keep_;
  Side views_;

  static Status encode(const uint8_t* input, const Bitmap& layout, std::vector<uint8_t>& output) {
    output.resize(layout.bytes());
    return output.empty() ? Status::ok
        : layout.pack({input, layout.elements()}, {output.data(), output.size()});
  }
};

struct Scratch {
  TrainingStorage tape;
  Partitions split;

  const Partitions* partitions() const & {
    return split.parts ? &split : nullptr;
  }

  const Partitions* partitions() const && = delete;
};

class HostWork {
public:
  Status allocate(const Plan& plan, Scratch& output) {
    const auto grid = plan.grid();
    Partitions::Size partial{};
    uint32_t parts = plan.shape().partitions;
    if (parts) {
      Status status = Partitions::capacity(grid, parts, partial);
      if (status != Status::ok) {
        return status;
      }
    }
    records_.resize(plan.sizes().tape_bytes ? grid.query_rows() : 0);
    corrections_.resize(plan.backward() ? grid.query_rows() : 0);
    contributions_.resize(plan.parameters() ? grid.heads : 0);
    fragments_.resize(partial.records / sizeof(Record));
    numerators_.resize(partial.numerators / sizeof(double));
    output.tape = {address(records_), address(corrections_), address(contributions_)};
    output.split = {address(fragments_), address(numerators_), parts};
    return Status::ok;
  }

private:
  std::vector<Record> records_;
  std::vector<Correction> corrections_;
  std::vector<Contribution> contributions_;
  std::vector<Record> fragments_;
  std::vector<double> numerators_;
};

Outcome workspace(const Engine& engine, const Plan& plan, Allocation& allocation, Scratch& output) {
  auto sizes = plan.sizes();
  size_t bytes = sizes.tape_bytes + sizes.split_bytes;
  if (!bytes) {
    output = {};
    return {};
  }
  Outcome outcome = allocation.allocate(engine.context(), bytes);
  if (!outcome.success()) {
    return outcome;
  }
  Scratch scratch;
  Buffer storage = allocation.buffer();
  Status status = Status::ok;
  if (sizes.tape_bytes) {
    Buffer segment;
    status = storage.subrange(0, sizes.tape_bytes, segment);
    if (status == Status::ok) {
      if (plan.backward()) {
        status = TrainingStorage::bind(segment, plan.grid(), plan.parameters(), scratch.tape);
      } else {
        scratch.tape.state = segment;
      }
    }
  }
  if (status == Status::ok && sizes.split_bytes) {
    Buffer segment;
    status = storage.subrange(sizes.tape_bytes, sizes.split_bytes, segment);
    if (status == Status::ok) {
      status = Partitions::bind(segment, plan.grid(), plan.shape().partitions, scratch.split);
    }
  }
  if (status != Status::ok) {
    return {status, Stage::address};
  }
  output = scratch;
  return {};
}

/// Keep backend diagnostics for transport errors and synthesize a
/// validation error only for a failure between launches.
Outcome complete(const Report& report, const Host&) {
  return report.success() ? Outcome{} : Outcome{report.status, Stage::validate};
}

Outcome complete(const Report& report, const Device& device) {
  if (report.success()) {
    return {};
  }
  if (!device.last().success()) {
    return device.last();
  }
  return {report.status, Stage::validate};
}

template <typename Runner>
Outcome compute(Runner& runner, const Plan& plan, const Views& views, const Side& side,
                const Scratch& scratch) {
  Dense dense;
  Status status = plan.rules(side, views.at(bias), views.at(head_scales).data, views.at(slopes).data,
                             dense.rules);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  dense.queries = views.at(query);
  dense.keys = views.at(key);
  dense.values = views.at(value);
  Training training;
  Report report;
  auto result = views.at(output);
  auto split = scratch.partitions();
  if (plan.backward()) {
    report = training.record(runner, dense, result, scratch.tape, split);
  } else {
    report = forward(runner, Attention{dense, result, scratch.tape.state}, split);
  }
  if (!report.success()) {
    return complete(report, runner);
  }
  auto inspect = [&](Slot destination, Statistic statistic) {
    if (!plan.layout().has(destination)) {
      return true;
    }
    Inspect read{dense.rules, scratch.tape.state, views.at(destination), statistic};
    return report.submit(runner, Step::publish, read);
  };
  if (!inspect(logsumexp, Statistic::log_partition) || !inspect(entropy, Statistic::entropy)) {
    return complete(report, runner);
  }
  if (!plan.backward()) {
    return {};
  }
  Leaves leaves{views.at(d_query), views.at(d_key), views.at(d_value),
                views.at(d_bias), views.at(d_heads), views.at(d_shared)};
  report = training.backward(runner, views.at(upstream), leaves, views.at(g_logsumexp), views.at(g_entropy));
  return complete(report, runner);
}

Outcome prepare(const aigpu_attn_shape& shape, const aigpu_attn_arrays& arrays, uint64_t budget,
                Plan& plan, Request& request, Payload& payload) {
  Status status = Plan::build(shape, plan);
  if (status == Status::ok && plan.sizes().device_bytes > budget) {
    return {Status::insufficient_storage, Stage::allocate};
  }
  if (status == Status::ok) {
    status = request.prepare(plan, arrays);
  }
  if (status == Status::ok) {
    status = payload.prepare(plan, request);
  }
  return status == Status::ok ? Outcome{} : Outcome{status, Stage::validate};
}

} // namespace

Outcome requirements(const aigpu_attn_shape& shape, aigpu_attn_sizes& sizes) {
  Plan plan;
  Status status = Plan::build(shape, plan);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  sizes = plan.sizes();
  return {};
}

Outcome host(const aigpu_attn_shape& shape, aigpu_attn_arrays arrays, uint32_t workers) {
  if (!workers) {
    return {Status::invalid_argument, Stage::validate};
  }
  Plan plan;
  Request request;
  Payload payload;
  Outcome outcome = prepare(shape, arrays, UINT64_MAX, plan, request, payload);
  if (!outcome.success()) {
    return outcome;
  }
  return ports::host(plan.layout(), request.bindings(), [&](const Views& views) -> Outcome {
    HostWork storage;
    Scratch scratch;
    Status status = storage.allocate(plan, scratch);
    if (status != Status::ok) {
      return {status, Stage::allocate};
    }
    Host runner{workers};
    return compute(runner, plan, views, payload.views(), scratch);
  });
}

Outcome run(Engine& engine, uint64_t budget, const aigpu_attn_shape& shape, aigpu_attn_arrays arrays) {
  Plan plan;
  Request request;
  Payload payload;
  Outcome outcome = prepare(shape, arrays, budget, plan, request, payload);
  if (!outcome.success()) {
    return outcome;
  }
  auto launch = [&](const Views& views) {
    Allocation metadata;
    Side side;
    Outcome transfer = payload.upload(engine, plan.auxiliary(), metadata, side);
    if (!transfer.success()) {
      return transfer;
    }
    Allocation storage;
    Scratch scratch;
    transfer = workspace(engine, plan, storage, scratch);
    if (!transfer.success()) {
      return transfer;
    }
    Device runner(engine);
    return compute(runner, plan, views, side, scratch);
  };
  return ports::run(engine, plan.sizes().arena_bytes, plan.layout(), request.bindings(), launch);
}

} // namespace aigpu::flash::attention
