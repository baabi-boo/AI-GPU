// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "pack_layout.hpp"

namespace aigpu::blas::wmma {

/// Input planes use PanelInfo::shape(). Sections contain whole adjacent
/// rows or columns so no two workers update the same metadata word.
struct alignas(8) Repack {
  Dispatch dispatch;
  PanelInfo info;
  Buffer data;
  Buffer scales;
  PackedBuffers output;
  Buffer statistics;

  Status check(PanelMap& map, quant::Capacity& capacity) const {
    Status status = dispatch.check();
    if (status != Status::ok) {
      return status;
    }
    status = PanelMap::compute(info, map);
    if (status != Status::ok) {
      return status;
    }
    status = quant::storage_for(info.shape(), capacity);
    if (status != Status::ok) {
      return status;
    }
    status = data.check(capacity.data_bytes);
    if (status != Status::ok) {
      return status;
    }
    status = scales.check(capacity.scale_bytes);
    if (status != Status::ok) {
      return status;
    }
    status = output.check(map);
    if (status != Status::ok) {
      return status;
    }
    if (!statistics.absent()) {
      size_t bytes;
      if (!kernels::checked_mul(dispatch.workers(), sizeof(Pruning), bytes)) {
        return Status::overflow;
      }
      status = statistics.check(bytes, alignof(Pruning));
      if (status != Status::ok) {
        return status;
      }
    }
    auto reports = dispatch.reports.region();
    auto metrics = statistics.region();
    auto payload = data.region();
    auto metadata = scales.region();
    if (reports.overlaps(payload) || reports.overlaps(metadata) || reports.overlaps(metrics)
        || metrics.overlaps(payload) || metrics.overlaps(metadata) || payload.overlaps(metadata)
        || output.overlaps(reports) || output.overlaps(metrics)
        || output.overlaps(payload) || output.overlaps(metadata)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t worker) const {
    PanelMap map;
    quant::Capacity capacity;
    Status status = check(map, capacity);
    if (status != Status::ok) {
      return status;
    }
    kernels::Interval sections;
    status = kernels::partition(map.sections(), dispatch.workers(), worker, sections);
    if (status != Status::ok) {
      return status;
    }
    Pruning metrics;
    if (sections.begin != sections.end) {
      status = pack(map, capacity, sections, metrics);
    }
    if (status == Status::ok && !statistics.absent()) {
      statistics.as<Pruning>()[worker] = metrics;
    }
    return status;
  }

  /// Combine a complete metrics readback after checking all reports.
  Status summarize(kernels::Span<const Pruning> entries, Pruning& result) const {
    if (statistics.absent()) {
      return Status::invalid_argument;
    }
    PanelMap map;
    quant::Capacity capacity;
    Status status = check(map, capacity);
    if (status != Status::ok) {
      return status;
    }
    status = entries.check(dispatch.workers());
    if (status != Status::ok) {
      return status;
    }
    Pruning total;
    for (size_t worker = 0; worker < dispatch.workers(); ++worker) {
      const Pruning& entry = entries[worker];
      kernels::Interval sections;
      kernels::partition(map.sections(), dispatch.workers(), worker, sections);
      size_t first = kernels::minimum<size_t>(info.lines, sections.begin * map.lines_per_tile());
      size_t last = kernels::minimum<size_t>(info.lines, sections.end * map.lines_per_tile());
      size_t cells = (last - first) * info.depth;
      if (entry.reserved || !kernels::finite(entry.max_error) || entry.max_error < 0
          || !__builtin_isfinite(entry.squared_error) || entry.squared_error < 0
          || entry.removed > cells || entry.retained_nonzero > cells - entry.removed
          || (info.policy == Policy::dense && entry.retained_nonzero != 0)
          || (info.policy != Policy::prune && entry.removed != 0)
          || (entry.removed == 0 && (entry.max_error != 0 || entry.squared_error != 0))) {
        return Status::malformed;
      }
      total.removed += entry.removed;
      total.retained_nonzero += entry.retained_nonzero;
      total.squared_error += entry.squared_error;
      total.max_error = kernels::maximum(entry.max_error, total.max_error);
    }
    if (!__builtin_isfinite(total.squared_error)) {
      return Status::overflow;
    }
    result = total;
    return Status::ok;
  }

private:
  Status pack(const PanelMap& map, quant::Capacity capacity, kernels::Interval sections,
              Pruning& metrics) const {
    size_t first = sections.begin * map.lines_per_tile();
    size_t last = kernels::minimum<size_t>(info.lines, sections.end * map.lines_per_tile());
    size_t count = last - first;
    PanelInfo part = info;
    part.lines = static_cast<uint32_t>(count);
    PanelMap local;
    Status status = PanelMap::compute(part, local);
    if (status != Status::ok) {
      return status;
    }
    quant::Input input;
    input.shape = part.shape();
    input.data = data.as<const uint8_t>().slice(first * capacity.line_bytes,
                                                count * capacity.line_bytes);
    if (capacity.scales_per_line != 0) {
      input.scales = scales.as<const uint8_t>().slice(first * capacity.scales_per_line,
                                                      count * capacity.scales_per_line);
    }
    auto values = output.values.as<uint32_t>();
    auto scale = output.scales.as<uint32_t>();
    auto selectors = output.selectors.as<uint32_t>();
    size_t offset = sections.begin;
    detail::Writer writer{
        local,
        values.slice(offset * (map.value_bytes() / map.sections() / 4), local.value_bytes() / 4),
        scale.slice(offset * (map.scale_bytes() / map.sections() / 4), local.scale_bytes() / 4),
        selectors.slice(offset * (map.selector_bytes() / map.sections() / 4), local.selector_bytes() / 4),
        metrics};
    return writer.write(input);
  }
};

static_assert(sizeof(Repack) == 136 && offsetof(Repack, output) == 72);

} // namespace aigpu::blas::wmma
