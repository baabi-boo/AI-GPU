// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "pullback.hpp"

namespace aigpu::dnn::pcen {

namespace detail {

struct Reverse {
  static bool required(const Model& model) {
    return model.gradients();
  }

  static size_t tasks(const Model& model) {
    return model.config.batches;
  }

  static size_t elements(const Model& model) {
    return model.count(DInput) + model.count(DReference) + model.count(DInitial);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    for (size_t b = range.begin; b < range.end; ++b) {
      Record item(data, b);
      auto status = item.open();
      if (status == Status::ok) {
        status = process(item, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  static void initialize(const Record& item) {
    auto seed = item.data.source(FinalUpstream);
    auto suffix = item.row(Suffix);
    for (size_t c = 0; c < item.cfg.channels; ++c) {
      suffix.set(c, {seed.data ? seed[item.state(c)] : 0, 0});
    }
    if (item.model.wants(AIGPU_PCEN_STATE)) {
      item.row(InitialSums).clear();
    }
    size_t parts = item.model.parameters();
    for (size_t p = 0; p < parts; ++p) {
      item.row(ParameterSums, p).clear();
    }
  }

  /// Each checkpoint is the prior state of its chunk. Replay just
  /// enough steps to recover the other prior states in the same
  /// precision. Stride one reads directly from the forward tape.
  static Status chunk(const Record& item, size_t begin, size_t end, Metrics& metrics) {
    Row saved = item.row(Checkpoints, begin/item.cfg.stride);
    if (item.cfg.stride > 1) {
      Row current = item.row(Current);
      current.copy(saved);
      for (size_t t = begin; t < end; ++t) {
        item.row(Replay, t-begin).copy(current);
        if (t + 1 < end) {
          auto status = advance(item, t, current, nullptr);
          if (status != Status::ok) {
            return status;
          }
        }
      }
    }
    while (end > begin) {
      size_t t = --end;
      auto previous = item.cfg.stride == 1 ? saved : item.row(Replay, t-begin);
      auto status = transpose(item, t, previous, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  static Status process(const Record& item, Metrics& metrics) {
    initialize(item);
    size_t end = item.frames;
    size_t stride = item.cfg.stride;
    while (end) {
      size_t begin = ((end-1)/stride)*stride;
      auto status = chunk(item, begin, end, metrics);
      if (status != Status::ok) {
        return status;
      }
      end = begin;
    }
    if (item.model.wants(AIGPU_PCEN_STATE)) {
      Row gradient = item.row(item.frames ? InitialSums : Suffix);
      for (size_t c = 0; c < item.cfg.channels; ++c) {
        auto status = item.data.write(DInitial, item.state(c), gradient.get(c).value(), metrics);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    auto status = item.pad(DInput, metrics);
    return status == Status::ok ? item.pad(DReference, metrics) : status;
  }
};

} // namespace detail

using Reverse = batch::Pass<Model, detail::Reverse>;

} // namespace aigpu::dnn::pcen
