// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tensor.hpp"

namespace aigpu::tensor {

struct alignas(8) Metrics {
  uint64_t elements = 0;
  quant::Statistics conversion;

  Status check() const {
    if (conversion.clipped > elements || conversion.underflow > elements
        || conversion.zeros > elements || conversion.underflow > conversion.zeros
        || conversion.saturated_scales > elements || conversion.input_peak < 0
        || conversion.max_error < 0 || !kernels::finite(conversion.input_peak)
        || !kernels::finite(conversion.max_error)) {
      return Status::malformed;
    }
    if (!elements && (conversion.input_peak != 0 || conversion.max_error != 0)) {
      return Status::malformed;
    }
    return Status::ok;
  }

  Status add(const Metrics& other) {
    Status status = other.check();
    if (status != Status::ok) {
      return status;
    }
    if (other.elements > UINT64_MAX - elements) {
      return Status::overflow;
    }
    elements += other.elements;
    conversion.clipped += other.conversion.clipped;
    conversion.underflow += other.conversion.underflow;
    conversion.zeros += other.conversion.zeros;
    conversion.saturated_scales += other.conversion.saturated_scales;
    conversion.input_peak = kernels::maximum(conversion.input_peak, other.conversion.input_peak);
    conversion.max_error = kernels::maximum(conversion.max_error, other.conversion.max_error);
    return Status::ok;
  }
};

/// Encoding owns a complete group-aligned segment of one physical line.
/// The maximum of 32 lanes makes every segment start on a byte boundary.
class Writer {
public:
  static Status open(const Tensor& view, Writer& result) {
    Status status = view.check(Access::writable);
    if (status != Status::ok) {
      return status;
    }
    Writer writer;
    writer.view_ = &view;
    writer.spec_ = view.spec();
    writer.code_ = quant::encoding(view.format);
    writer.group_ = writer.spec_.group_size();
    result = writer;
    return Status::ok;
  }

  static Status open(const Tensor&&, Writer&) = delete;

  Status store(Chunk chunk, Span<const float> input, Metrics& metrics) const {
    if (!view_ || chunk.line >= view_->lines() || chunk.start % chunk_width != 0
        || chunk.start >= view_->width()
        || chunk.count != kernels::minimum(chunk_width, view_->width() - chunk.start)) {
      return Status::invalid_argument;
    }
    Status status = input.check(chunk.count);
    if (status != Status::ok) {
      return status;
    }
    if (metrics.elements > UINT64_MAX - chunk.count) {
      return Status::overflow;
    }
    uint32_t raw[chunk_width];
    uint8_t scales[2];
    Metrics segment;
    segment.elements = chunk.count;
    if (group_ == 1) {
      status = convert(input, 0, chunk.count, spec_.tensor_scale, raw, segment.conversion);
    } else {
      for (size_t start = 0; start < chunk.count; start += group_) {
        size_t end = kernels::minimum(start + group_, chunk.count);
        float peak = 0;
        for (size_t lane = start; lane < end; ++lane) {
          float value = input[lane];
          if (!kernels::finite(value)) {
            return Status::nonfinite;
          }
          peak = kernels::maximum(peak, kernels::magnitude(value));
        }
        float scale;
        status = quant::detail::choose_scale(spec_, peak, scales[start / group_], scale,
                                              segment.conversion);
        if (status != Status::ok) {
          return status;
        }
        status = convert(input, start, end, scale, raw, segment.conversion);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    if (status != Status::ok) {
      return status;
    }
    status = metrics.add(segment);
    if (status != Status::ok) {
      return status;
    }
    commit(chunk, raw, scales);
    return Status::ok;
  }

private:
  Status convert(Span<const float> source, size_t start, size_t end, float scale,
                 uint32_t* raw, quant::Statistics& statistics) const {
    for (size_t i = start; i < end; ++i) {
      Status status = quant::detail::convert(source[i], scale, code_, raw[i], statistics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  void commit(Chunk chunk, const uint32_t* raw, const uint8_t* scales) const {
    size_t offset = chunk.line * view_->pitch + chunk.start * code_.bits / 8;
    auto bytes = view_->data.as<uint8_t>().data + offset;
    size_t groups = kernels::ceil_div(chunk.count, group_);
    size_t occupied = kernels::ceil_div(groups * group_ * code_.bits, 8);
    // Clear every tail bit, including the unused lanes of a final MX block.
    for (size_t i = 0; i < occupied; ++i) {
      bytes[i] = 0;
    }
    for (size_t i = 0; i < chunk.count; ++i) {
      quant::detail::write_code(bytes, i, code_.bits, raw[i]);
    }
    if (group_ != 1) {
      auto metadata = view_->scales.as<uint8_t>();
      size_t first = chunk.line * view_->scale_pitch + chunk.start / group_;
      for (size_t group = 0; group < groups; ++group) {
        metadata[first + group] = scales[group];
      }
    }
  }

  const Tensor* view_ = nullptr;
  quant::Specification spec_{};
  quant::Encoding code_{};
  size_t group_ = 0;
};

/// Combine the device dispatch with an operation's fixed-width descriptor.
/// Reports are mandatory. A metrics allocation requests one record per worker.
template <typename Operation>
struct alignas(8) Launch {
  kernels::Dispatch dispatch;
  Buffer metrics;
  Operation operation;

  Status check() const {
    Status status = dispatch.check();
    if (status != Status::ok) {
      return status;
    }
    if (!metrics.absent()) {
      size_t bytes;
      if (!kernels::checked_mul(dispatch.workers(), sizeof(Metrics), bytes)) {
        return Status::overflow;
      }
      status = metrics.check(bytes, alignof(Metrics));
      if (status != Status::ok) {
        return status;
      }
    }
    status = operation.check();
    if (status != Status::ok) {
      return status;
    }
    Region flags = dispatch.reports.region();
    if (operation.overlaps(flags) || operation.overlaps(metrics.region())
        || flags.overlaps(metrics.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  /// Run after checking this descriptor and matching the actual launch grid.
  void execute(size_t worker) const {
    Metrics record;
    Status status = operation.run(dispatch.workers(), worker, record);
    if (status == Status::ok && !metrics.absent()) {
      metrics.as<Metrics>()[worker] = record;
    }
    dispatch.report(worker, status);
  }

  Status collect(Span<const uint32_t> flags, Span<const Metrics> entries,
                 uint32_t& failed, Metrics& result) const {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    status = dispatch.collect(flags, failed);
    if (status != Status::ok) {
      return status;
    }
    return summarize(entries, failed, result);
  }

  /// For callers which already collected all completion words via Dispatch.
  Status summarize(Span<const Metrics> entries, uint32_t& failed, Metrics& result) const {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    if (metrics.absent()) {
      if (!entries.empty()) {
        return Status::invalid_argument;
      }
      result = {};
      return Status::ok;
    }
    status = entries.check(dispatch.workers());
    if (status != Status::ok) {
      return status;
    }
    Metrics total;
    for (uint32_t worker = 0; worker < dispatch.workers(); ++worker) {
      status = total.add(entries[worker]);
      if (status != Status::ok) {
        failed = worker;
        return status;
      }
    }
    if (total.elements != operation.elements()) {
      return Status::incomplete;
    }
    result = total;
    return Status::ok;
  }
};

/// Explicit synchronous host path with the same ownership of chunks as the device.
template <typename Operation>
Status run_host(const Operation& operation, size_t workers, Metrics& result) {
  if (!workers || workers > UINT32_MAX) {
    return Status::invalid_shape;
  }
  Status status = operation.check();
  if (status != Status::ok) {
    return status;
  }
  Metrics total;
  for (size_t worker = 0; worker < workers; ++worker) {
    Metrics local;
    status = operation.run(workers, worker, local);
    if (status != Status::ok) {
      return status;
    }
    status = total.add(local);
    if (status != Status::ok) {
      return status;
    }
  }
  if (total.elements != operation.elements()) {
    return Status::incomplete;
  }
  result = total;
  return Status::ok;
}

static_assert(sizeof(Metrics) == 48);

} // namespace aigpu::tensor
