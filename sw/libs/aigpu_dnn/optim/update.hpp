// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "algorithm.hpp"
#include "scan.hpp"

namespace aigpu::dnn::optim {

/// One master parameter plane and up to three state planes. Inputs
/// may have independent physical orientations and encodings.
struct Planes {
  Tensor fields[4];

  Status check(const Rules& rules, Access access) const {
    for (size_t i = 0; i < 4; ++i) {
      const auto& view = fields[i];
      if (!rules.present(i)) {
        if (!view.absent()) {
          return Status::invalid_argument;
        }
        continue;
      }
      Status status = require_shape(view, rules.shape.rows, rules.shape.cols, access);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  bool overlaps(Region other) const {
    for (const auto& field : fields) {
      if (field.overlaps(other)) {
        return true;
      }
    }
    return false;
  }
};

class StateReader {
public:
  static Status open(const Rules& rules, const Planes& input, StateReader& result) {
    Status status = rules.check();
    if (status == Status::ok) {
      status = input.check(rules, Access::input);
    }
    if (status != Status::ok) {
      return status;
    }
    StateReader reader;
    for (size_t i = 0; i < 4; ++i) {
      reader.enabled_[i] = rules.present(i);
      if (reader.enabled_[i]) {
        status = tensor::Reader::open(input.fields[i], reader.readers_[i]);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    result = reader;
    return Status::ok;
  }

  static Status open(const Rules&, const Planes&&, StateReader&) = delete;

  Status read(size_t row, size_t col, Point& output) const {
    if (!enabled_[0]) {
      return Status::wrong_order;
    }
    Point point;
    float* targets[] = {&point.parameter, &point.first, &point.second, &point.third};
    for (size_t i = 0; i < 4; ++i) {
      if (enabled_[i]) {
        Status status = readers_[i].read(row, col, *targets[i]);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    output = point;
    return Status::ok;
  }

private:
  bool enabled_[4]{};
  tensor::Reader readers_[4];
};

/// Fuse direction, state updates and optional model-weight requantization.
/// All outputs have a common orientation. Each 32-lane destination chunk
/// has one writer, including when a group ends inside a quantization block.
struct alignas(8) Update {
  Rules rules;
  Gradient gradient;
  Buffer decision;
  Planes current;
  Planes next;
  Tensor model;

  size_t elements() const {
    return targets().elements();
  }

  bool overlaps(Region other) const {
    return rules.table.region().overlaps(other) || gradient.overlaps(other)
        || decision.region().overlaps(other) || current.overlaps(other) || targets().overlaps(other);
  }

  Status check() const {
    Status status = gradient.check(rules);
    if (status == Status::ok) {
      status = records<Decision>(decision, 1);
    }
    if (status == Status::ok) {
      status = current.check(rules, Access::input);
    }
    if (status == Status::ok) {
      status = next.check(rules, Access::writable);
    }
    auto output = targets();
    if (status == Status::ok) {
      status = output.check(rules.shape.rows, rules.shape.cols);
    }
    if (status != Status::ok) {
      return status;
    }
    if (decision.region().overlaps(rules.table.region()) || gradient.overlaps(decision.region())
        || current.overlaps(decision.region()) || current.overlaps(rules.table.region())
        || output.overlaps(rules.table.region()) || output.overlaps(decision.region())
        || output.overlaps(gradient.raw.region()) || output.overlaps(gradient.tensor)) {
      return Status::overlap;
    }
    for (const auto& input : current.fields) {
      if (output.overlaps(input)) {
        return Status::overlap;
      }
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    const auto& evidence = decision.as<const Decision>()[0];
    Status status = evidence.check(rules);
    if (status != Status::ok) {
      return status;
    }
    if (evidence.summary.skipped) {
      return Status::rejected;
    }
    StateReader state;
    status = StateReader::open(rules, current, state);
    if (status != Status::ok) {
      return status;
    }
    Unscale gradients;
    status = Unscale::open(rules, gradient, gradients);
    if (status != Status::ok) {
      return status;
    }
    Cursor cursor;
    status = cursor.open(rules);
    if (status != Status::ok) {
      return status;
    }
    Step step;
    uint64_t end = 0;
    bool enabled = false;
    auto update = [&](size_t row, size_t col, float* output) {
      size_t index = row * rules.shape.cols + col;
      Status result = cursor.locate(index);
      if (result != Status::ok) {
        return result;
      }
      Group group = cursor.selected();
      if (group.end != end) {
        result = step.prepare(group);
        if (result != Status::ok) {
          return result;
        }
        end = group.end;
        enabled = active(group);
      }
      Point before;
      result = state.read(row, col, before);
      if (result != Status::ok) {
        return result;
      }
      Sample sample;
      if (enabled) {
        result = gradients.read(index, sample);
        if (result != Status::ok) {
          return result;
        }
        if (sample.overflow) {
          return Status::wrong_order;
        }
      }
      Point after;
      result = step.evaluate(before, sample.value * evidence.summary.coefficient, after);
      if (result != Status::ok) {
        return result;
      }
      output[0] = after.parameter;
      output[1] = after.first;
      output[2] = after.second;
      output[3] = after.third;
      output[4] = after.parameter;
      return Status::ok;
    };
    return targets().assign(workers, worker, metrics, update);
  }

private:
  tensor::Destinations<5> targets() const & {
    return {{&next.fields[0], &next.fields[1], &next.fields[2], &next.fields[3], &model}};
  }
};

static_assert(sizeof(Planes) == 256 && sizeof(Update) == 752);
static_assert(sizeof(tensor::Launch<Update>) == 792);

} // namespace aigpu::dnn::optim
