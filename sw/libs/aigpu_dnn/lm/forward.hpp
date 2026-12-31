// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "storage.hpp"

namespace aigpu::dnn::lm {

/// Workers produce disjoint vocabulary segments. Only an explicitly
/// requested logit matrix leaves this pass at full vocabulary width.
struct alignas(8) Project {
  Storage data;

  bool overlaps(Region region) const {
    return data.overlaps(region);
  }

  size_t tasks() const {
    return data.shape.partials();
  }

  size_t elements() const {
    return data.shape.logits();
  }

  Status check() const {
    return data.check();
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval range;
    Status status = kernels::partition(tasks(), workers, worker, range);
    if (status != Status::ok || range.begin == range.end) {
      return status;
    }
    Projection projection;
    LabelsView labels(data);
    status = Projection::open(data, projection);
    if (status == Status::ok) {
      status = labels.open();
    }
    if (status != Status::ok) {
      return status;
    }
    const auto& shape = data.shape;
    size_t segments = shape.segments();
    auto output = data.planes[Shards].as<Partial>();
    for (size_t task = range.begin; task < range.end; ++task) {
      Slice slice;
      TargetRow target;
      status = shape.segment(task % segments, slice);
      if (status == Status::ok) {
        status = labels.row(task / segments, target);
      }
      if (status != Status::ok) {
        return status;
      }
      Partial part;
      part.row = target.row;
      part.first = slice.first;
      for (size_t column = slice.first; column < slice.end; ++column) {
        Score score;
        double mass;
        status = projection.value(target.row, column, score);
        if (status == Status::ok) {
          status = labels.value(target, column, mass);
        }
        if (status == Status::ok) {
          status = part.push(column, score, mass, target.primary == column);
        }
        if (status == Status::ok && shape.has(AIGPU_LM_LOGITS)) {
          size_t cell = size_t(target.row) * shape.config.classes + column;
          status = data.write(Logits, cell, score.value, metrics);
        }
        if (status != Status::ok) {
          return status;
        }
      }
      status = part.check(target.row, slice, target.primary);
      if (status != Status::ok) {
        return status;
      }
      output[task] = part;
    }
    return Status::ok;
  }
};

/// Restore token order and emit the pieces of the reverse tape needed
/// both by the target gradient and the centered projection transpose.
struct alignas(8) Classify {
  Storage data;

  bool overlaps(Region region) const {
    return data.overlaps(region);
  }

  size_t tasks() const {
    return data.shape.config.rows;
  }

  size_t elements() const {
    return (data.shape.has(AIGPU_LM_LOG_PARTITION) ? tasks() : 0)
         + (data.shape.reduction() == Reduction::rows ? tasks() : 0);
  }

  Status check() const {
    return data.check();
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval range;
    Status status = kernels::partition(tasks(), workers, worker, range);
    if (status != Status::ok || range.begin == range.end) {
      return status;
    }
    LabelsView labels(data);
    status = labels.open();
    if (status != Status::ok) {
      return status;
    }
    for (size_t index = range.begin; index < range.end; ++index) {
      TargetRow target;
      status = labels.row(index, target);
      if (status == Status::ok) {
        status = classify(index, target, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  Status classify(size_t index, const TargetRow& target, Metrics& metrics) const {
    const auto& shape = data.shape;
    auto shards = data.planes[Shards].as<const Partial>();
    size_t segments = shape.segments();
    Partial combined;
    combined.row = index;
    for (size_t part = 0; part < segments; ++part) {
      const auto& next = shards[index * segments + part];
      Slice slice;
      Status status = shape.segment(part, slice);
      if (status == Status::ok) {
        status = next.check(index, slice, target.primary);
      }
      if (status == Status::ok) {
        status = combined.append(next, target.primary);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    Row row;
    LossRecord evidence;
    Status status = Row::finalize(shape, index, target, combined, row, evidence);
    if (status == Status::ok && shape.has(AIGPU_LM_LOG_PARTITION)) {
      status = data.write(Partition, index, row.partition(), metrics);
    }
    if (status == Status::ok && shape.reduction() == Reduction::rows) {
      status = data.write(Loss, index, evidence.loss(), metrics);
    }
    if (status != Status::ok) {
      return status;
    }
    if (shape.has(AIGPU_LM_PREDICTION)) {
      data.planes[Predictions].as<uint32_t>()[index] = row.winner;
    }
    data.planes[Distributions].as<Row>()[index] = row;
    data.planes[Evidence].as<LossRecord>()[index] = evidence;
    return Status::ok;
  }
};

/// The denominator is calculated exactly once from the hard labels.
/// Preserve an independent sum for chunked perplexity evaluation.
struct alignas(8) Summarize {
  Storage data;

  bool overlaps(Region region) const {
    return data.overlaps(region);
  }

  size_t tasks() const {
    return 1;
  }

  size_t elements() const {
    return data.shape.reduction() == Reduction::rows ? 0 : 1;
  }

  Status check() const {
    return data.check();
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    if (worker >= workers) {
      return Status::invalid_argument;
    }
    if (worker) {
      return Status::ok;
    }
    const auto& shape = data.shape;
    const auto& c = shape.config;
    auto evidence = data.planes[Evidence].as<const LossRecord>();
    auto rows = data.planes[Distributions].as<const Row>();
    Statistics stats;
    Status status = objectives::aggregate(evidence, c.classes, shape.reduction(),
                                          data.planes[Classes], stats);
    if (status == Status::ok) {
      status = stats.check(c.rows, c.classes, shape.reduction());
    }
    if (status != Status::ok) {
      return status;
    }
    Total hard;
    for (size_t index = 0; index < rows.size; ++index) {
      status = rows[index].check(shape, index);
      if (status != Status::ok) {
        return status;
      }
      const auto& record = evidence[index];
      if (record.ignored()) {
        if (rows[index].hard_nll || rows[index].penalty_gradient) {
          return Status::malformed;
        }
      } else if (record.prediction != rows[index].winner || record.count != c.classes) {
        return Status::wrong_order;
      }
      hard.add(rows[index].hard_nll);
    }
    if (!hard.valid()) {
      return Status::overflow;
    }
    if (elements()) {
      status = data.write(Loss, 0, stats.objective, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    const auto& totals = stats.summary;
    Summary report{
      {totals.active, totals.ignored, totals.correct, totals.entropy.value(),
       totals.regularization.value(), totals.weights.value(), stats.denominator, stats.objective},
      hard.value()
    };
    data.planes[Report].as<Summary>()[0] = report;
    data.planes[Batch].as<Statistics>()[0] = stats;
    return Status::ok;
  }
};

static_assert(sizeof(Project) == 384 && sizeof(Classify) == 384 && sizeof(Summarize) == 384);

} // namespace aigpu::dnn::lm
