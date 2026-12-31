// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "codec.hpp"
#include "observe.hpp"

namespace aigpu::quant::delayed {

/// Quantize one physical chunk at a time, preserving zero padding.
class ChunkEncoder {
public:
  static Status open(const Tensor& output, Buffer restored, ChunkEncoder& result) {
    Status status = output.check(Access::writable);
    if (status == Status::ok && !restored.absent()) {
      status = storage<float>(restored, output.elements());
    }
    if (status != Status::ok) {
      return status;
    }
    if (output.overlaps(restored.region())) {
      return Status::overlap;
    }
    ChunkEncoder encoder;
    status = Codec::open(output.spec(), encoder.codec_);
    if (status != Status::ok) {
      return status;
    }
    encoder.destination_ = output;
    encoder.restore_ = restored.as<float>();
    result = encoder;
    return Status::ok;
  }

  Status store(size_t index, Span<const float> values, Metrics& metrics) const {
    tensor::Chunk part;
    Status status = destination_.chunk(index, part);
    if (status == Status::ok) {
      status = values.check(part.count);
    }
    if (status != Status::ok) {
      return status;
    }
    if (destination_.overlaps(values.region(part.count))
        || restore_.region(restore_.size).overlaps(values.region(part.count))) {
      return Status::overlap;
    }
    auto spec = destination_.spec();
    bool grouped = spec.scaling != Scaling::uniform;
    size_t width = grouped ? spec.group_size() : part.count;
    size_t groups = kernels::ceil_div(part.count, width);
    Lane encoded[tensor::chunk_width];
    uint8_t factors[2];
    Metrics segment;
    segment.elements = part.count;
    for (size_t i = 0; i < groups; ++i) {
      size_t begin = i * width;
      size_t end = kernels::minimum(part.count, begin + width);
      float peak = 0;
      for (size_t j = begin; j < end; ++j) {
        if (!kernels::finite(values[j])) {
          return Status::nonfinite;
        }
        peak = kernels::maximum(peak, kernels::magnitude(values[j]));
      }
      BlockScale scale;
      status = codec_.block(peak, scale);
      if (status != Status::ok) {
        return status;
      }
      factors[i] = scale.raw;
      segment.conversion.saturated_scales += scale.saturated;
      for (size_t j = begin; j < end; ++j) {
        status = codec_.encode(values[j], scale.value, encoded[j], segment.conversion);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    status = metrics.add(segment);
    if (status != Status::ok) {
      return status;
    }
    write(part, encoded, groups * width, factors, grouped ? groups : 0);
    return Status::ok;
  }

private:
  Codec codec_;
  Tensor destination_;
  Span<float> restore_;

  void write(tensor::Chunk part, const Lane* encoded, size_t padded,
             const uint8_t* factors, size_t groups) const {
    uint8_t bits = encoding(destination_.format).bits;
    size_t offset = part.line * destination_.pitch + part.start * bits / 8;
    uint8_t* line = destination_.data.as<uint8_t>().data + offset;
    size_t bytes = kernels::ceil_div(padded * bits, 8);
    for (size_t i = 0; i < bytes; ++i) {
      line[i] = 0;
    }
    for (size_t i = 0; i < part.count; ++i) {
      detail::write_code(line, i, bits, encoded[i].code);
      if (!restore_.empty()) {
        size_t row;
        size_t col;
        destination_.coordinate(part.line, part.start + i, row, col);
        restore_[row * destination_.cols + col] = encoded[i].restored;
      }
    }
    if (groups) {
      size_t start = part.line * destination_.scale_pitch + part.start / destination_.spec().group_size();
      auto scales = destination_.scales.as<uint8_t>();
      for (size_t i = 0; i < groups; ++i) {
        scales[start + i] = factors[i];
      }
    }
  }
};

/// Each cast reads the original matrix, including when constructing a
/// second representation with blocks in the orthogonal orientation.
struct alignas(8) Cast {
  Tensor input;
  Tensor output;
  Buffer restored;

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region other) const {
    return input.overlaps(other) || output.overlaps(other) || restored.region().overlaps(other);
  }

  Status check() const {
    if (input.rows != output.rows || input.cols != output.cols) {
      return Status::invalid_shape;
    }
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    ChunkEncoder encoder;
    status = ChunkEncoder::open(output, restored, encoder);
    if (status != Status::ok) {
      return status;
    }
    if (input.overlaps(output) || input.overlaps(restored.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval interval;
    Status status = kernels::partition(output.chunks(), workers, worker, interval);
    if (status != Status::ok || interval.begin == interval.end) {
      return status;
    }
    tensor::Reader reader;
    status = tensor::Reader::open(input, reader);
    if (status != Status::ok) {
      return status;
    }
    ChunkEncoder encoder;
    status = ChunkEncoder::open(output, restored, encoder);
    if (status != Status::ok) {
      return status;
    }
    for (size_t index = interval.begin; index < interval.end; ++index) {
      tensor::Chunk part;
      status = output.chunk(index, part);
      if (status != Status::ok) {
        return status;
      }
      float values[tensor::chunk_width];
      for (size_t i = 0; i < part.count; ++i) {
        size_t row;
        size_t col;
        output.coordinate(part.line, part.start + i, row, col);
        status = reader.read(row, col, values[i]);
        if (status != Status::ok) {
          return status;
        }
      }
      status = encoder.store(index, {values, part.count}, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

static_assert(tensor::chunk_width == 32 && sizeof(Cast) == 144);

} // namespace aigpu::quant::delayed
