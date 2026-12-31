// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::decode::detail {

/// The published record is either absent or has a complete sequence
/// of valid nonblank labels. A negative marker distinguishes missing
/// ranks from the valid empty transcript.
struct Transcript {
  double* record;
  double* labels;

  void discard() const {
    record[0] = -1;
    record[1] = record[2] = 0;
  }

  void store(size_t length, Total score) const {
    record[0] = static_cast<double>(length);
    record[1] = score.high;
    record[2] = score.low;
  }

  Status read(size_t frames, const Config& c, bool& present, size_t& length, Total& score) const {
    if (record[0] == -1) {
      present = false;
      length = 0;
      score = {};
      return Status::ok;
    }
    double n = record[0];
    if (!(n >= 0 && n <= frames) || static_cast<size_t>(n) != n) {
      return Status::malformed;
    }
    for (size_t i = 0; i < static_cast<size_t>(n); ++i) {
      double index = labels[i];
      if (!(index >= 0 && index < c.classes) || index == c.blank
          || static_cast<uint32_t>(index) != index) {
        return Status::malformed;
      }
    }
    Total mass{record[1], record[2]};
    if (!mass.valid()) {
      return Status::malformed;
    }
    present = true;
    length = static_cast<size_t>(n);
    score = mass;
    return Status::ok;
  }

  uint32_t at(size_t index) const {
    return static_cast<uint32_t>(labels[index]);
  }
};

/// Borrow one batch slice of a checked frame. Scratch is partitioned
/// by sequence, with traceback storage reused across the returned ranks.
class Sequence {
public:
  Sequence(const Data& data, size_t batch)
      : config(data.model.config), model(data.model), data_(data), batch_(batch) {}

  Sequence(const Data&&, size_t) = delete;

  Status open() {
    if (batch_ >= config.batches) {
      return Status::invalid_argument;
    }
    size_t frames = control(InputLengths)[batch_];
    if (frames > config.tokens) {
      return Status::malformed;
    }
    target.frames = frames;
    target.blank = config.blank;
    if (model.forced()) {
      target.length = control(ReferenceLengths)[batch_];
      if (target.length > config.targets) {
        return Status::malformed;
      }
      if (target.length) {
        size_t offset = batch_ * config.targets;
        target.labels = control(References) + offset;
        if (model.has(AIGPU_DECODE_WINDOWS)) {
          target.first = control(First) + offset;
          target.stop = control(Stop) + offset;
        }
      }
      return target.check(config.classes);
    }
    return Status::ok;
  }

  size_t index(size_t rank) const {
    return batch_ * config.paths + rank;
  }

  Transcript transcript(size_t rank) const {
    size_t i = index(rank);
    return {data_.temporary(Records).data + i * Model::record_words,
            data_.temporary(Transcripts).data + i * config.tokens};
  }

  double* slice(size_t slot) const {
    auto values = data_.temporary(slot);
    return values.data ? values.data + (values.size / config.batches) * batch_ : nullptr;
  }

  Emission emission(size_t time) const {
    size_t at = (batch_ * config.tokens + time) * config.classes;
    return {data_.source(Emissions).data + at, data_.source(Bias).data, config.classes,
            config.kind, config.scale, config.cap};
  }

  Total prior(uint32_t previous, uint32_t symbol) const {
    Total prior{config.bonus, 0};
    auto scores = data_.source(Transition);
    if (scores.data) {
      prior.add(scores[size_t(previous) * config.classes + symbol]);
    }
    return prior;
  }

  Status analyze(size_t time, const Emission& row, Normalizer& result) const {
    ctc::Distribution distribution;
    Status status = distribution.evaluate(row);
    if (status == Status::ok) {
      result = distribution.normalizer;
      if (auto* records = slice(Normalizers)) {
        result.store(records + time * 4);
      }
    }
    return status;
  }

  Status restore(size_t time, Normalizer& result) const {
    if (auto* records = slice(Normalizers)) {
      return Normalizer::load(records + time * 4, config.classes, result);
    }
    result = {};
    return Status::ok;
  }

  const Config& config;
  const Model& model;
  ctc::Target target;

private:
  const Data& data_;
  size_t batch_;

  const uint32_t* control(size_t slot) const {
    return data_.planes[slot].as<const uint32_t>().data;
  }
};

} // namespace aigpu::dnn::decode::detail
