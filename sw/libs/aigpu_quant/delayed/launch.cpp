// SPDX-License-Identifier: Apache-2.0
#include "launch.hpp"
#include "plan.hpp"
#include "runner.hpp"

#include <algorithm>
#include <vector>

namespace aigpu::quant::delayed::native {
namespace {

using Allocation = blas::wmma::detail::Allocation;

template <typename T>
Buffer address(const T* data, size_t count) {
  return count ? Buffer{reinterpret_cast<uintptr_t>(data), count * sizeof(T)} : Buffer{};
}

template <typename T>
Buffer address(const std::vector<T>& data) {
  return address(data.data(), data.size());
}

aigpu_q_metrics report(const Metrics& measures) {
  const auto& stats = measures.conversion;
  return {stats.clipped, stats.underflow, stats.zeros, stats.saturated_scales,
          stats.input_peak, stats.max_error};
}

/// The packed arrays are private until both representations, including
/// optional device-generated reconstructions, have passed validation.
class Payload {
public:
  void allocate(const Plan& plan, Layout order) {
    auto sizes = plan.sizes();
    bool rows = order == Layout::row_major;
    data_.resize(rows ? sizes.row_bytes : sizes.column_bytes);
    scales_.resize(rows ? sizes.row_scales : sizes.column_scales);
    restored_.resize(plan.recipe().restore(order) ? sizes.elements : 0);
    order_ = order;
  }

  void bind(Workspace& storage) const {
    bool rows = order_ == Layout::row_major;
    storage.set(rows ? Segment::rows : Segment::columns, address(data_));
    storage.set(rows ? Segment::row_scales : Segment::column_scales, address(scales_));
    storage.set(rows ? Segment::restored : Segment::restored_columns, address(restored_));
  }

  Outcome read(const Engine& engine, const Plan& plan, const Allocation& storage) {
    bool rows = order_ == Layout::row_major;
    auto read = [&](Segment slot, auto& values) -> Outcome {
      auto extent = plan.extent(slot);
      if (!extent.bytes) {
        return {};
      }
      if (extent.bytes != values.size() * sizeof(values[0])) {
        return {Status::wrong_order, Stage::read_results};
      }
      return storage.read(engine.context(), extent.offset, values.data(), extent.bytes, Stage::read_results);
    };
    Outcome outcome = read(rows ? Segment::rows : Segment::columns, data_);
    if (outcome.success()) {
      outcome = read(rows ? Segment::row_scales : Segment::column_scales, scales_);
    }
    if (outcome.success()) {
      outcome = read(rows ? Segment::restored : Segment::restored_columns, restored_);
    }
    return outcome;
  }

  Status verify(const Recipe& recipe, float scale) const {
    auto shape = recipe.shape(order_, scale);
    Input input{shape, {data_.data(), data_.size()}, {scales_.data(), scales_.size()}};
    Reader reader;
    Status status = Reader::open(input, reader);
    if (status != Status::ok) {
      return status;
    }
    if (!restored_.empty()) {
      for (size_t row = 0; row < shape.rows; ++row) {
        for (size_t col = 0; col < shape.cols; ++col) {
          if (bits_of(reader(row, col)) != bits_of(restored_[row * shape.cols + col])) {
            return Status::malformed;
          }
        }
      }
    }
    return Status::ok;
  }

  void publish(aigpu_q_arrays arrays) const {
    bool rows = order_ == Layout::row_major;
    std::copy(data_.begin(), data_.end(), rows ? arrays.rows : arrays.columns);
    if (!scales_.empty()) {
      std::copy(scales_.begin(), scales_.end(), rows ? arrays.row_scales : arrays.column_scales);
    }
    if (!restored_.empty()) {
      std::copy(restored_.begin(), restored_.end(), rows ? arrays.restored : arrays.restored_columns);
    }
  }

private:
  std::vector<uint8_t> data_;
  std::vector<uint8_t> scales_;
  std::vector<float> restored_;
  Layout order_ = Layout::row_major;
};

class Publication {
public:
  Publication(const Plan& plan, aigpu_q_arrays arrays)
    : arrays_(arrays)
    , recipe_(plan.recipe())
    , history_{arrays.history, plan.config().history}
    , peers_{arrays.peers, plan.config().peers} {
    rows_.allocate(plan, Layout::row_major);
    if (recipe_.columns()) {
      columns_.allocate(plan, Layout::column_major);
    }
  }

  void bind(Workspace& storage) const {
    rows_.bind(storage);
    if (recipe_.columns()) {
      columns_.bind(storage);
    }
  }

  Outcome read(const Engine& engine, const Plan& plan, const Allocation& storage) {
    Outcome outcome = rows_.read(engine, plan, storage);
    if (outcome.success() && recipe_.columns()) {
      outcome = columns_.read(engine, plan, storage);
    }
    return outcome;
  }

  Status validate(const Decision& decision) const {
    return History::verify(recipe_, *arrays_.state, history_.read_only(), peers_, decision);
  }

  Outcome commit(const Decision& decision, Summary summary) const {
    Status status = rows_.verify(recipe_, decision.used);
    if (status == Status::ok && recipe_.columns()) {
      status = columns_.verify(recipe_, decision.used);
    }
    if (status == Status::ok) {
      status = History::commit(recipe_, *arrays_.state, history_, peers_, decision);
    }
    if (status != Status::ok) {
      return {status, Stage::publish};
    }
    rows_.publish(arrays_);
    if (recipe_.columns()) {
      columns_.publish(arrays_);
    }
    *arrays_.summary = summary;
    return {};
  }

private:
  aigpu_q_arrays arrays_;
  Recipe recipe_;
  Span<float> history_;
  Span<const float> peers_;
  Payload rows_;
  Payload columns_;
};

template <typename Submit, typename Read>
Outcome execute(const Plan& plan, const Workspace& work, State state, const Publication& publication,
                Submit submit, Read read, Decision& decision, Summary& summary) {
  Observe scan;
  Calibrate calibrate;
  Status status = plan.calibration(work, state, scan, calibrate);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  Metrics measures;
  Outcome outcome = submit(scan, measures);
  if (outcome.success()) {
    outcome = submit(calibrate, measures);
  }
  if (outcome.success()) {
    outcome = read(decision);
  }
  if (!outcome.success()) {
    return outcome;
  }
  status = publication.validate(decision);
  if (status != Status::ok) {
    return {status, Stage::read_statistics};
  }
  auto cast = [&](Layout layout, aigpu_q_metrics& result) -> Outcome {
    Cast operation;
    Status status = plan.operation(work, decision.used, layout, operation);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    Metrics metrics;
    Outcome outcome = submit(operation, metrics);
    if (!outcome.success()) {
      return outcome;
    }
    if (metrics.elements != plan.sizes().elements || metrics.conversion.input_peak != decision.local) {
      return {Status::incomplete, Stage::read_statistics};
    }
    result = report(metrics);
    return {};
  };
  summary = {{}, {}, decision.observed, decision.reference, decision.used, decision.next};
  outcome = cast(Layout::row_major, summary.rows);
  if (outcome.success() && plan.recipe().columns()) {
    outcome = cast(Layout::column_major, summary.columns);
  }
  return outcome;
}

Outcome prepare(const Configuration& shape, aigpu_q_arrays arrays, uint64_t budget, Plan& plan) {
  Status status = Plan::build(shape, plan);
  if (status == Status::ok && plan.sizes().device_bytes > budget) {
    return {Status::insufficient_storage, Stage::allocate};
  }
  if (status == Status::ok) {
    status = plan.check(arrays);
  }
  return status == Status::ok ? Outcome{} : Outcome{status, Stage::validate};
}

Outcome upload(const Engine& engine, const Plan& plan, aigpu_q_arrays arrays,
               Allocation& storage, Workspace& work) {
  auto context = engine.context();
  Outcome outcome = storage.allocate(context, plan.sizes().device_bytes);
  if (!outcome.success()) {
    return outcome;
  }
  Status status = plan.bind(storage.buffer(), work);
  if (status != Status::ok) {
    return {status, Stage::address};
  }
  auto write = [&](Segment slot, const float* values) {
    Extent field = plan.extent(slot);
    if (outcome.success() && field.bytes) {
      outcome = storage.write(context, field.offset, values, field.bytes, Stage::upload);
    }
  };
  write(Segment::input, arrays.input);
  write(Segment::history, arrays.history);
  write(Segment::peers, arrays.peers);
  return outcome;
}

} // namespace

Outcome requirements(const Configuration& shape, aigpu_q_sizes& sizes) {
  Plan plan;
  Status status = Plan::build(shape, plan);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  sizes = plan.sizes();
  return {};
}

Outcome host(const Configuration& shape, aigpu_q_arrays arrays, uint32_t workers) {
  if (!workers) {
    return {Status::invalid_argument, Stage::validate};
  }
  Plan plan;
  Outcome outcome = prepare(shape, arrays, UINT64_MAX, plan);
  if (!outcome.success()) {
    return outcome;
  }
  Publication publication(plan, arrays);
  Workspace work;
  std::vector<Maximum> maxima(tiles(shape));
  Decision evidence;
  work.set(Segment::maxima, address(maxima));
  work.set(Segment::decision, address(&evidence, 1));
  work.set(Segment::history, address(arrays.history, shape.history));
  work.set(Segment::peers, address(arrays.peers, shape.peers));
  work.set(Segment::input, address(arrays.input, plan.sizes().elements));
  publication.bind(work);
  auto submit = [workers](const auto& operation, Metrics& metrics) -> Outcome {
    Status status = tensor::run_host(operation, workers, metrics);
    return status == Status::ok ? Outcome{} : Outcome{status, Stage::validate};
  };
  auto read = [&](Decision& data) {
    data = evidence;
    return Outcome{};
  };
  Decision decision;
  Summary summary;
  outcome = execute(plan, work, *arrays.state, publication, submit, read, decision, summary);
  return outcome.success() ? publication.commit(decision, summary) : outcome;
}

Outcome run(Engine& engine, uint64_t budget, const Configuration& shape, aigpu_q_arrays arrays) {
  Plan plan;
  Outcome outcome = prepare(shape, arrays, budget, plan);
  if (!outcome.success()) {
    return outcome;
  }
  if (!engine.collecting()) {
    return {Status::invalid_argument, Stage::validate};
  }
  Publication publication(plan, arrays);
  Allocation storage;
  Workspace work;
  outcome = upload(engine, plan, arrays, storage, work);
  if (!outcome.success()) {
    return outcome;
  }
  auto submit = [&](const auto& operation, Metrics& metrics) {
    return engine.run(operation, &metrics);
  };
  auto read = [&](Decision& data) {
    auto field = plan.extent(Segment::decision);
    return storage.read(engine.context(), field.offset, &data, field.bytes, Stage::read_statistics);
  };
  Decision decision;
  Summary summary;
  outcome = execute(plan, work, *arrays.state, publication, submit, read, decision, summary);
  if (outcome.success()) {
    outcome = publication.read(engine, plan, storage);
  }
  return outcome.success() ? publication.commit(decision, summary) : outcome;
}

} // namespace aigpu::quant::delayed::native
